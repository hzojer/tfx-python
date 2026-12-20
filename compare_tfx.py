"""Render two TFX questionnaire text dumps so they can be compared line by line.

Steps (see chat.txt):
  1. drop PDF page header/footer lines
  2. drop empty lines
  3. put each answer directly below its question (no tabs/indent)
  4. file names come from config.ini
  5. identical questions end up on the same line number in both outputs
  6. results are written to the configured output directory

Usage:  python compare_tfx.py [config.ini]
"""
import configparser
import difflib
import re
import sys
from collections import Counter
from dataclasses import dataclass, field
from pathlib import Path

# ----------------------------------------------------------------- config

@dataclass
class Config:
    left: Path
    right: Path
    output_dir: Path
    answer_min_indent: int = 40
    wrap_min_length: int = 30


def load_config(path: Path) -> Config:
    cp = configparser.ConfigParser()
    cp.read(path, encoding="utf-8")
    f, p = cp["files"], cp["parsing"] if "parsing" in cp else {}
    return Config(
        left=Path(f["left"]), right=Path(f["right"]), output_dir=Path(f["output_dir"]),
        answer_min_indent=int(p.get("answer_min_indent", 40)),
        wrap_min_length=int(p.get("wrap_min_length", 30)),
    )

# ----------------------------------------------------------------- step 1+2: clean / paginate

PAGE_START = re.compile(r"^TFX - Client Home\s+https?://")
PAGE_END = re.compile(r"^\s*\d+ of \d+\s+\d{1,2}/\d{1,2}/\d{4}, \d{1,2}:\d{2}\s*$")


def split_pages(text: str) -> list[list[str]]:
    """Return pages as lists of non-empty lines with PDF header/footer removed."""
    pages, cur = [], []
    for raw in text.replace("\f", "\n").splitlines():
        line = raw.rstrip()
        if PAGE_START.match(line.strip()) or PAGE_END.match(line):
            if cur:
                pages.append(cur)
                cur = []
            continue
        if line.strip():
            cur.append(line)
    if cur:
        pages.append(cur)
    return pages

# ----------------------------------------------------------------- step 3: parse into items

@dataclass
class Item:
    kind: str                       # "header" or "qa"
    question: str = ""
    answers: list[str] = field(default_factory=list)

    @property
    def key(self) -> str:
        return self.kind + ":" + " ".join(self.question.split()).lower()

    def lines(self) -> list[str]:
        if self.kind == "header":
            return [f"## {self.question}"]
        return [self.question or "(continued)"] + (self.answers or ["(no answer)"])


def indent(line: str) -> int:
    return len(line) - len(line.lstrip())


def page_question_indent(page: list[str], cfg: Config) -> int:
    """Most common indent among non-answer lines = the question indent of this page."""
    c = Counter(indent(l) for l in page if indent(l) < cfg.answer_min_indent)
    return c.most_common(1)[0][0] if c else 0


FUNCTION_WORDS = {"of", "the", "or", "a", "an", "to", "your", "for", "and", "in", "any", "you",
                  "that", "with", "on", "at", "by", "from", "usd", "is", "are", "was", "were", "did",
                  "without", "over", "during", "between", "about", "not", "have", "has", "had", "do", "does", "be", "as", "if", "than", "into"}
def ends_sentence(text: str) -> bool:
    return text.endswith(("?", ":", ")")) or (text.endswith(".") and not text.endswith("U.S."))


def continues(prev: str, nxt: str, cfg: Config) -> bool:
    """Does text line `nxt` continue the (wrapped) question line `prev`?"""
    if ends_sentence(prev):
        return False
    if prev.endswith("-") or prev.split()[-1].lower().strip(",") in FUNCTION_WORDS:
        return True
    if len(prev) < cfg.wrap_min_length:
        return False
    first = nxt[0]
    return (first.islower() or first.isdigit() or len(nxt.split()) == 1
            or nxt.endswith("?"))


def parse(text: str, cfg: Config) -> list[Item]:
    """Answers precede their question in the dump; wrapped questions span several lines,
    and an answer may sit between two lines of the same question."""
    # flatten pages into (is_answer, is_header, text)
    flat: list[tuple[str, str]] = []
    for page in split_pages(text):
        qind = page_question_indent(page, cfg)
        for line in page:
            s = line.strip()
            if indent(line) >= cfg.answer_min_indent:
                flat.append(("answer", s))
            elif " / " in s or indent(line) > qind:
                flat.append(("header", s))
            else:
                flat.append(("text", s))

    items: list[Item] = []
    cur: Item | None = None
    last = ""                          # last question text line of cur

    def flush():
        nonlocal cur
        if cur is not None:
            items.append(cur)
            cur = None

    for i, (kind, s) in enumerate(flat):
        if kind == "header":
            flush()
            items.append(Item("header", s))
        elif kind == "answer":
            nxt = flat[i + 1] if i + 1 < len(flat) else ("", "")
            if (cur and cur.question and not cur.answers
                    and nxt[0] == "text" and continues(last, nxt[1], cfg)):
                cur.answers.append(s)              # answer sits inside a split question
            else:
                flush()
                cur = Item("qa", answers=[s])      # answer of the question that follows
        else:
            if cur is None:
                cur = Item("qa", question=s)
            elif not cur.question:
                cur.question = s
            elif continues(last, s, cfg):
                cur.question += ("" if cur.question.endswith("-") else " ") + s
            else:
                flush()
                cur = Item("qa", question=s)
            last = s
    flush()
    return items


# ----------------------------------------------------------------- step 5: align

def align(a: list[Item], b: list[Item]) -> tuple[list[str], list[str]]:
    """Return two equally long line lists where equal questions share a line number."""
    out_a: list[str] = []
    out_b: list[str] = []

    def emit(x: list[Item], y: list[Item]):
        for i in range(max(len(x), len(y))):
            la = x[i].lines() if i < len(x) else []
            lb = y[i].lines() if i < len(y) else []
            n = max(len(la), len(lb))
            out_a.extend(la + [""] * (n - len(la)))
            out_b.extend(lb + [""] * (n - len(lb)))

    sm = difflib.SequenceMatcher(None, [i.key for i in a], [i.key for i in b], autojunk=False)
    for tag, i1, i2, j1, j2 in sm.get_opcodes():
        emit(a[i1:i2], b[j1:j2])
    return out_a, out_b

# ----------------------------------------------------------------- main

def main(argv: list[str]) -> None:
    from pdf_items import pdf_items          # reads the ORIGINAL PDFs; raw text never written out
    import redact_txt
    here = Path(__file__).parent
    cp = configparser.ConfigParser()
    cp.read(Path(argv[1]) if len(argv) > 1 else here / "config.ini", encoding="utf-8")
    cfg = load_config(Path(argv[1]) if len(argv) > 1 else here / "config.ini")
    redact = cp.getboolean("privacy", "redact", fallback=True)
    items = [pdf_items(p, mark_redacted=redact) for p in (cfg.left, cfg.right)]
    if redact:
        # map file is named after the questionnaire folder, e.g. synonym_map_Questionaire2.txt
        map_name = f"synonym_map_{cfg.left.parent.name}.txt"
        smap = redact_txt.SynonymMap(Path(cp["privacy"]["map_dir"]) / map_name)
        for it in items:                                # collect first so both files share one map
            redact_txt.collect_values(it, smap)
        for it in items:
            redact_txt.apply_map(it, smap)
        smap.save()
        print(f"synonym map: {len(smap.values)} entries -> {smap.path}")
        print("values still present after redaction:", sum(redact_txt.leaks(it, smap) for it in items))
    else:
        print("WARNING: redact = false in config.ini - output contains the REAL sensitive values")
    lines_l, lines_r = align(*items)
    cfg.output_dir.mkdir(parents=True, exist_ok=True)
    for src, lines in ((cfg.left, lines_l), (cfg.right, lines_r)):
        dest = cfg.output_dir / (src.stem + ".txt")
        dest.write_text("\n".join(lines) + "\n", encoding="utf-8")
        print(f"wrote {dest} ({len(lines)} lines)")


if __name__ == "__main__":
    main(sys.argv)
