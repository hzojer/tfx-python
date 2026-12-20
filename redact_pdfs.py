"""Redact sensitive values from the TFX questionnaire PDFs (true redaction: the text
and the underlying raster pixels are removed, not just covered).

Steps
  1. find each numbered question and the answer(s) beside it
  2. a question that asks for a sensitive item (name, address, DOB, SSN/ITIN/social security,
     account / routing / IBAN number, uploaded file name ...) gets its answer redacted
     (plain Yes/No style answers are kept)
  3. every redacted value is also searched on all pages and redacted wherever else it occurs
  4. pattern sweep for SSN, Austrian social security no., IBAN, e-mail, long digit strings
  5. verify that nothing sensitive is left in the redacted PDF's text

Only counts are printed, never the values.   Usage: python redact_pdfs.py [config.ini]
"""
import configparser
import re
import sys
from pathlib import Path

import pymupdf

# ----------------------------------------------------------------- rules

QUESTION_NO = re.compile(r"^\d+(\.\d+)+(/\d+)?\s")  # "5.3.1 ..." or "19.2.1/2 ..." (repeated blocks)
SENSITIVE_Q = re.compile(
    r"\bname|address|\bcity\b|\bzip\b|postal|post code|state/province|date of birth|\bdob\b|"
    r"social security|\bssn\b|\bitin\b|account number|routing|\biban\b|swift|\bbic\b|passport|"
    r"phone|e-?mail|tax id|\btin\b|identity protection|\bpin\b|upload|joint owner|"
    r"\bbirth|account holder|institution",
    re.I)
KEEP_ANSWER = re.compile(r"^(yes|no|n/a|don'?t know|i don'?t know|none)$", re.I)
PATTERNS = [                                          # value patterns redacted anywhere
    r"\b\d{3}-\d{2}-\d{4}\b",                         # US SSN / ITIN with dashes
    r"\b\d{3} \d{2} \d{4}\b",
    r"\b\d{4}[ .]?\d{2}[ .]?\d{2}[ .]?\d{2}\b",       # Austrian SV-Nr (NNNN DDMMYY)
    r"\b[A-Z]{2}\d{2}(?: ?[A-Z0-9]{4}){2,7} ?[A-Z0-9]{1,4}\b",   # IBAN
    r"[\w.+-]+@[\w-]+\.[\w.-]+",                      # e-mail
    r"\b\d{9,}\b",                                    # routing / account / SSN without dashes
]
ANSWER_X = 300           # answers start right of this x (pt); questions start at ~58
MARGIN_TOP, MARGIN_BOTTOM = 25, 770   # ignore the browser header / footer lines

# ----------------------------------------------------------------- step 1+2: locate answers

def text_lines(page):
    """Yield (text, bbox) for every text line inside the body area of the page."""
    for b in page.get_text("dict")["blocks"]:
        for l in b.get("lines", []):
            t = "".join(s["text"] for s in l["spans"]).strip()
            x0, y0, x1, y1 = l["bbox"]
            if t and MARGIN_TOP < y0 < MARGIN_BOTTOM:
                yield t, pymupdf.Rect(l["bbox"])


def questions_and_answers(page):
    """Return [(question_text, [(answer_text, rect), ...])] for one page.

    An answer sits beside its question, usually ~10pt above the question's first line
    (vertically centred in the field), so it is attached to the nearest question block.
    """
    lines = sorted(text_lines(page), key=lambda tr: (tr[1].y0, tr[1].x0))
    qs = []                                           # [first_y, last_y, text, answers]
    answers = []
    for t, r in lines:
        if r.x0 < ANSWER_X:
            if QUESTION_NO.match(t):
                qs.append([r.y0, r.y1, t, []])
            elif r.x0 >= 62 or not qs:               # section header (slightly indented): skip
                continue
            else:
                qs[-1][1] = r.y1
                qs[-1][2] += " " + t                 # wrapped question line
        else:
            answers.append((t, r))
    for t, r in answers:
        def gap(q):                                   # distance from answer to question block
            lo, hi = q[0] - 14, q[1]
            return max(lo - r.y0, r.y0 - hi, 0)
        if qs:
            min(qs, key=lambda q: (gap(q), -q[0]))[3].append((t, r))
    return [(q[2], q[3]) for q in qs]


def find_sensitive(page):
    """Return list of (value, rect) for sensitive answers on this page."""
    hits = []
    for question, answers in questions_and_answers(page):
        if not SENSITIVE_Q.search(question):
            continue
        for text, rect in answers:
            if not KEEP_ANSWER.match(text):
                hits.append((text, rect))
    return hits

# ----------------------------------------------------------------- step 3+4: sweep

def pattern_values(page):
    text = page.get_text()
    return {m.group(0) for p in PATTERNS for m in re.finditer(p, text)}


def redact_page(page, rects):
    for r in rects:
        page.add_redact_annot(pymupdf.Rect(r) + (-1, -1, 1, 1), fill=(0, 0, 0))
    page.apply_redactions(images=pymupdf.PDF_REDACT_IMAGE_PIXELS,
                          graphics=pymupdf.PDF_REDACT_LINE_ART_NONE)


def redact_pdf(src: Path, dest: Path) -> dict:
    doc = pymupdf.open(src)
    values: set[str] = set()
    for page in doc:                                  # pass 1: collect values
        values.update(v for v, _ in find_sensitive(page))
        values.update(pattern_values(page))
    values = {v for v in values if len(v) >= 4 or not KEEP_ANSWER.match(v) and len(v) >= 3}
    stats = {"pages": len(doc), "values": len(values), "boxes": 0}
    for page in doc:                                  # pass 2: redact everywhere
        rects = [r for _, r in find_sensitive(page)]
        for v in values:
            rects.extend(page.search_for(v))
        stats["boxes"] += len(rects)
        redact_page(page, rects)
    doc.set_metadata({})
    doc.save(dest, garbage=4, deflate=True, clean=True)
    doc.close()
    stats["leaks"] = verify(dest, values)
    return stats

# ----------------------------------------------------------------- step 5: verify

def verify(dest: Path, values: set[str]) -> int:
    """Count sensitive values still present in the redacted PDF's text."""
    text = "\n".join(p.get_text() for p in pymupdf.open(dest))
    flat = re.sub(r"\s+", " ", text)
    leaks = sum(1 for v in values if re.sub(r"\s+", " ", v) in flat)
    leaks += sum(len(re.findall(p, text)) for p in PATTERNS)
    return leaks

# ----------------------------------------------------------------- main

def main(argv):
    cp = configparser.ConfigParser()
    cp.read(Path(argv[1]) if len(argv) > 1 else Path(__file__).parent / "config.ini", encoding="utf-8")
    src_dir, out_dir = Path(cp["pdf"]["source_dir"]), Path(cp["pdf"]["redacted_dir"])
    out_dir.mkdir(parents=True, exist_ok=True)
    for pdf in sorted(src_dir.glob("*.pdf")):
        dest = out_dir / pdf.name
        s = redact_pdf(pdf, dest)
        print(f"{pdf.name}: {s['pages']} pages, {s['values']} distinct values, "
              f"{s['boxes']} boxes, leaks left: {s['leaks']}")


if __name__ == "__main__":
    main(sys.argv)
