# TFX questionnaire comparison

Renders two TFX questionnaires (exported as PDF) into redacted, line-aligned text files so
they can be compared side by side. Sensitive values are replaced by placeholders before any
text file is written.

## Quick start

```
.venv\Scripts\python.exe compare_tfx.py
```

Uses the local `.venv` (Python 3.11). Dependencies: `requirements.txt` (`pymupdf`).
All paths and settings are in `config.ini`.

## Pipeline

1. **Read the original PDFs** (`[files] left` / `right`). Question/answer pairs are located
   by position: numbered questions (e.g. `5.3.1 Spouse First Name`) sit at the left, answers
   at x >= 300 pt. Section headers become `## ...` lines.
2. **Collect sensitive values** from questions about names, addresses, city/zip/state,
   date of birth, SSN/ITIN/social security (US and Austria), account/routing/IBAN numbers,
   institution names, PIN and uploaded file names. Plain Yes/No style answers are kept.
   A pattern sweep also catches SSNs, Austrian social security numbers, IBANs, e-mails and
   long digit strings anywhere in the text.
3. **Replace with placeholders** from a shared synonym map, e.g. `[NAME_2]`, `[SSN_1]`,
   `[DOB_1]`. The same value gets the same placeholder in both files. Names are mapped word
   by word so first/last names and "Spouse : First Last" stay consistent.
4. **Verify** that no mapped value is left in the output (printed as
   "values still present after redaction", must be 0).
5. **Align** both files (`difflib`) so identical questions are on the same line number;
   missing questions are padded with blank lines. Answers are directly below the question.
6. **Write** one `.txt` per PDF to `[files] output_dir` (currently `..\Questionaire2_txt`).

No unredacted text file is written unless `redact = false` is set in `config.ini`.

## Files

| File | Purpose |
|------|---------|
| `compare_tfx.py` | Entry point: config, alignment, output |
| `pdf_items.py` | Turns a PDF into header / question+answer items |
| `redact_txt.py` | Synonym map and text-level redaction |
| `redact_pdfs.py` | Optional: writes true-redacted PDF copies (text and pixels removed) to `[pdf] redacted_dir`. Not used by the text pipeline |
| `config.ini` | Input PDFs, output folder, map folder, parsing thresholds |
| `synonym_map_<folder>.txt` | Generated synonym map, named after the questionnaire folder (e.g. `synonym_map_Questionaire2.txt`) |
| `chat.txt` | Original request |

## Synonym map

`synonym_map_<questionnaire folder>.txt`, tab separated: `placeholder  category  real value`.
It is reused and extended on reruns so placeholder numbers stay stable.

**It contains the real sensitive values. Keep it private; do not share it or store it with the
redacted files.** Placeholder categories: NAME, SSN, DOB, ADDRESS, CITY, ZIP, STATE, ACCOUNT,
ROUTING, ORG (bank names), FILE (uploaded file names), PIN, EMAIL, PHONE.

## Configuration (`config.ini`)

- `[files]` `left`, `right`: the two original PDFs; `output_dir`: where the text files go.
- `[parsing]` `answer_min_indent`, `wrap_min_length`: only used by the legacy text parser
  in `compare_tfx.py`; the PDF pipeline does not need them.
- `[pdf]` `source_dir`, `redacted_dir`: used by `redact_pdfs.py` only.
- `[privacy]` `redact`: `true` (default) redacts via the synonym map; `false` skips redaction and
  writes the real values (no map is read or written; a warning is printed). `map_dir`: folder for the synonym map file.

## Known limits

- Redaction is rule based (keywords in the question text). Review the output before sharing,
  especially free-text answers.
- Remaining visible answers such as profession, country, account type, balances and
  account nicknames are deliberately not redacted.
- Questions worded differently for the two people are not matched and appear on separate lines.
- A sensitive question without a visible answer shows `[REDACTED]`.
