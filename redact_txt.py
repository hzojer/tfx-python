"""Text-level redaction with a synonym map.

Every sensitive value gets a placeholder such as [NAME_3]. The map is shared by all files
of a run (and stored in a text file), so the same value gets the same placeholder in both
questionnaires. NOTE: the map file contains the real values - keep it private.

Map file format (tab separated, one per line):  placeholder <TAB> category <TAB> value
"""
import re
from pathlib import Path

import redact_pdfs as R
from compare_tfx import Item

# question pattern -> category (first match wins; checked only if the answer is not Yes/No)
CATEGORIES = [
    (r"social security|\bssn\b|\bitin\b", "SSN"),
    (r"date of birth|\bdob\b|\bbirth", "DOB"),
    (r"routing", "ROUTING"),
    (r"account number|\biban\b|swift|\bbic\b", "ACCOUNT"),
    (r"identity protection|\bpin\b", "PIN"),
    (r"e-?mail", "EMAIL"),
    (r"phone", "PHONE"),
    (r"upload", "FILE"),
    (r"institution.*address|address", "ADDRESS"),
    (r"\bcity\b", "CITY"),
    (r"\bzip\b|postal|post code", "ZIP"),
    (r"state/province", "STATE"),
    (r"name of financial institution|institution", "ORG"),
    (r"\bname|joint owner|account holder", "NAME"),
]
PATTERN_CATEGORY = ["SSN", "SSN", "SSN_AT", "IBAN", "EMAIL", "NUMBER"]   # parallel to R.PATTERNS
NAME_STOPWORDS = {"spouse", "myself", "and", "the", "other", "joint", "owner"}


class SynonymMap:
    """value (case-insensitive) <-> placeholder, persisted in a text file."""

    def __init__(self, path: Path):
        self.path = path
        self.by_value: dict[str, str] = {}
        self.values: dict[str, str] = {}              # placeholder -> original value
        self.counters: dict[str, int] = {}
        if path.exists():
            for line in path.read_text(encoding="utf-8").splitlines():
                if line.strip() and not line.startswith("#"):
                    ph, cat, val = line.split("\t", 2)
                    self._add(ph, cat, val)

    def _add(self, ph, cat, val):
        self.by_value[val.lower()] = ph
        self.values[ph] = val
        n = int(re.search(r"_(\d+)\]", ph).group(1))
        self.counters[cat] = max(self.counters.get(cat, 0), n)

    def placeholder(self, category: str, value: str) -> str:
        key = value.lower()
        if key not in self.by_value:
            n = self.counters.get(category, 0) + 1
            self._add(f"[{category}_{n}]", category, value)
        return self.by_value[key]

    def save(self):
        self.path.parent.mkdir(parents=True, exist_ok=True)
        rows = sorted(self.values.items(), key=lambda kv: (kv[0].split("_")[0], int(kv[0].rstrip("]").split("_")[-1])))
        cats = {ph: ph[1:].rsplit("_", 1)[0] for ph in self.values}
        lines = ["# SYNONYM MAP - contains real sensitive values, keep private",
                 "# placeholder\tcategory\tvalue"]
        lines += [f"{ph}\t{cats[ph]}\t{val}" for ph, val in rows]
        self.path.write_text("\n".join(lines) + "\n", encoding="utf-8")


def category_of(question: str) -> str | None:
    if not R.SENSITIVE_Q.search(question):
        return None
    for pat, cat in CATEGORIES:
        if re.search(pat, question, re.I):
            return cat
    return "OTHER"


def collect_values(items: list[Item], smap: SynonymMap) -> None:
    """Register sensitive answers (and pattern matches) of one file in the map."""
    for it in items:
        if it.kind != "qa":
            continue
        cat = category_of(it.question)
        for ans in it.answers:
            if cat and not R.KEEP_ANSWER.match(ans) and ans != "[REDACTED]":
                if cat == "NAME":                      # names: map each word, not the whole string
                    for tok in re.split(r"[\s,:;]+", ans):
                        if len(tok) >= 3 and tok.lower() not in NAME_STOPWORDS:
                            smap.placeholder("NAME", tok)
                else:
                    smap.placeholder(cat, ans)
        text = " ".join([it.question] + it.answers)
        for pat, pcat in zip(R.PATTERNS, PATTERN_CATEGORY):
            for m in re.finditer(pat, text):
                smap.placeholder(pcat, m.group(0))


def apply_map(items: list[Item], smap: SynonymMap) -> None:
    """Replace every known value, longest first, in questions and answers (in place)."""
    values = sorted(smap.by_value, key=len, reverse=True)
    rx = re.compile("|".join(r"(?<!\w)" + re.escape(v) + r"(?!\w)" for v in values), re.I) if values else None
    if rx is None:
        return
    sub = lambda s: rx.sub(lambda m: smap.by_value[m.group(0).lower()], s)
    for it in items:
        it.question = sub(it.question)
        it.answers = [sub(a) for a in it.answers]


def leaks(items: list[Item], smap: SynonymMap) -> int:
    """Number of original values still present in the redacted items."""
    text = "\n".join(it.question + "\n" + "\n".join(it.answers) for it in items).lower()
    return sum(1 for v in smap.by_value if re.search(r"(?<!\w)" + re.escape(v) + r"(?!\w)", text))
