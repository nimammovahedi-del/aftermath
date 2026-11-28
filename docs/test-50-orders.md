# The 50-order test (2026-11-27)

**Question.** Can a model read FTC orders into obligations accurately enough to publish, with no human reading?

**Method.** 50 orders (30 administrative, 20 federal court, 2006 to 2026) were read by Sonnet readers using guide v1. Code checked every quote against the source text. Three fresh Sonnet reviewers then built their own answer key for 15 of the 50 before seeing the reading, and compared.

**Result.**
| Measure | Result | Pass mark |
|---|---|---|
| Quotes found verbatim in the source | 816 of 816 (100%) | 95% |
| Duties in the reviewers' key that the reading captured | 234 of 251 (93%) | none set |
| Missed duties rated major | 0 | |
| Missed duties rated minor | 19 | |
| Field errors rated major | 3 (one merged multi-deadline clause, one filled-in blank date, one open-ended duration shown as 0 days) | |
| Field errors rated minor | 51 | |
| Invented duties | 0 (2 entries recorded a third party's duty) | |
| Tone problems | 1 | |
| Reviewer verdict | 2 publishable as is, 13 after minor fixes, 0 need rework | |

**What it showed.**
1. The main weakness is merging duties with different deadlines into one row. Guide v2 forbids it with examples.
2. 10 of the 50 "orders" were the proposed or unsigned copy, and 6 bound only some defendants. The collector must prefer the entered order and the site must label proposed copies.
3. Some orders define their effective date apart from issuance. Guide v2 adds an `effective` anchor.
4. 12 of 50 print no usable start date, so their clocks cannot be turned into calendar dates from the order alone. Dates must come from the FTC case timeline.
5. Scanned PDFs (13 of 131 documents) have no text. They are skipped until free OCR is added.

The 50 files under `data/extracted/ftc/` were read with guide v1 and will be re-read under v2 in the full run.
