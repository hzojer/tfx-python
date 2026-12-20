"""Turn a (redacted) TFX questionnaire PDF into compare_tfx.Item objects.

Section headers become "header" items, numbered questions become "qa" items with their
answers directly attached. Questions that are sensitive but have no visible answer left
were redacted and are shown as [REDACTED].
"""
import re
from pathlib import Path

import pymupdf

import redact_pdfs as R
from compare_tfx import Item

NUMBER = re.compile(r"^\d+(\.\d+)+(/\d+)?\s+")


def pdf_items(path: Path, mark_redacted: bool = True) -> list[Item]:
    items: list[Item] = []
    for page in pymupdf.open(path):
        events = []                                   # (y, Item)
        for t, r in R.text_lines(page):               # section headers: unnumbered, slightly indented
            if r.x0 < R.ANSWER_X and 62 <= r.x0 and not R.QUESTION_NO.match(t):
                events.append((r.y0, Item("header", t)))
        for q, answers in R.questions_and_answers(page):
            y = min((r.y0 for _, r in answers), default=0)
            first_y = _question_y(page, q)
            answers_txt = [t for t, _ in answers]
            if mark_redacted and not answers_txt and R.SENSITIVE_Q.search(q):
                answers_txt = ["[REDACTED]"]
            events.append((first_y, Item("qa", NUMBER.sub("", q), answers_txt)))
        items.extend(it for _, it in sorted(events, key=lambda e: e[0]))
    return items


def _question_y(page, q: str) -> float:
    """y of the first line of question q (found by its number prefix)."""
    prefix = q.split(" ")[0]
    for t, r in R.text_lines(page):
        if r.x0 < R.ANSWER_X and t.startswith(prefix + " "):
            return r.y0
    return 0.0
