# Extraction guide: reading an order into obligations (v2)

You read one order's text file and write one JSON file. Code then checks your file. Nothing publishes unless every quote is found verbatim in the source text, so copy quotes exactly from the text file and never from memory.

## Output file
The batch entry gives `output_path`: `data/extracted/ftc/<order_id without the "ftc-" prefix>.json` (for a case with one order that is `<slug>.json`; a second order in the same case is `<slug>--<label>.json`). Use the entry's `order_id`, `title`, `order_url`, `sha256`, `order_doc_id` and `text_path` for the fields below. If the entry's `status` is `proposed`, the text is the proposed or unsigned copy: read it, and set `is_proposed_or_unsigned` from the text as rule 6 says.

```json
{
  "order_id": "<order_id from the batch entry>",
  "record_type": "order",
  "agency": "FTC",
  "title": "<case title from the test set entry>",
  "source_url": "<order_url>",
  "source_sha256": "<sha256>",
  "source_doc_id": "<order_doc_id>",
  "text_path": "<text_path>",
  "forum": "administrative | federal_court",
  "court": "<court name as written, or null>",
  "docket_numbers": ["C-4652"],
  "is_proposed_or_unsigned": false,
  "covers_only_some_parties": false,
  "anchor_dates": {"issuance": "2018-06-05", "entry": null, "signing": null, "filed": null},
  "term": {"anchor": "issuance", "amount": 20, "unit": "years", "quote": "<the sunset sentence>"},
  "respondents": [
    {"name_as_written": "Northrop Grumman Corporation", "role": "respondent",
     "entity_type": "company", "state": "DE", "address": "<as written, or null>", "identifiers": {}}
  ],
  "obligations": [
    {"clause": "II.A", "summary": "Plain-English duty in 40 words or fewer.",
     "category": "affirmative_act", "who": "Respondent",
     "quote": "verbatim text copied from the source",
     "deadline": {"anchor": "issuance", "amount": 60, "unit": "days"},
     "duration": {"anchor": "issuance", "amount": 20, "unit": "years"},
     "recurring": {"amount": 1, "unit": "years"},
     "reports_to": "Commission", "amount_usd": null, "judgment_usd": null, "suspended": false,
     "confidence": 0.9, "notes": null}
  ],
  "extraction": {"reader": "<your model family>", "guide": "v2", "date": "2026-11-27", "notes": "<anything a reviewer should know>"}
}
```

## Allowed values
- `category`: prohibition, affirmative_act, payment, notice, reporting, recordkeeping, assessment, divestiture, cooperation, term.
- clock `anchor`: entry, issuance, effective, service, signing, closing, fixed_date, event, none. With `fixed_date` give `"date": "YYYY-MM-DD"` and no amount. With `event` (for example "within 10 days after the Divestiture Date") give amount, unit and `"event": "<the defined term, as written>"`; amount 0 means "no later than the event". For a duty that lasts until an event with no fixed length, use a duration of `{"anchor": "event", "event": "<term>", "until_event": true}` with no amount. Use `null` for a clock that does not apply.
- `forum`: administrative or federal_court, decided from the document itself, not from the test set entry.
- clock `unit`: days, business_days, months, years. `amount` is an integer.
- `role`: respondent, defendant, individual_defendant, relief_defendant.
- `entity_type`: company, individual.

## Rules
1. **One obligation per distinct duty.** Split at the lettered paragraph (II.A, II.B) when the letters impose different duties. Do not split a single duty into its sub-items; a list of what a program must contain is one obligation. **Never merge duties that have different deadlines or different lengths.** The most common mistake is merging "deliver a copy of the order within 7 days" with "obtain signed acknowledgments within 30 days": those are two obligations. If one paragraph holds a 45-day notice, a 90-day report and a 10-day response duty, that is three obligations. Use clause ids like `VII.B(1)` when you split inside a letter.
2. **Skip what is not a duty of the respondent**: definitions, findings, jurisdiction, waivers, the Commission's own rights and duties, and retention of jurisdiction. A duty to let the agency inspect or interview is a duty (category cooperation).
3. **Always capture the standard back-end clauses** when present, one obligation each: order acknowledgments and distribution, compliance reports, notice of changes in corporate structure, recordkeeping, compliance monitoring and cooperation, third-party assessments, monitors or trustees.
4. **Money.** Category payment. `judgment_usd` is the full figure the order enters; `amount_usd` is what is actually payable now (0 when the whole judgment is suspended, null when the text does not say). Keep cents as written (594987.90, never truncated). Set `suspended: true` when any part is suspended. When one sum is paid in installments, record one obligation per installment with its own deadline, each carrying the same `judgment_usd`. Do not record the same sum twice under two clauses.
5. **Clocks.** `deadline` is when a one-time act is due. `duration` is how long a duty lasts. `recurring` is for repeated acts such as annual reports. Use the anchor the text uses: "date of issuance" is `issuance`; "entry of this Order" by a court is `entry`; "date of service" is `service`. "Effective date" is `effective` whenever the order defines it separately (for example publication on ftc.gov, or 60 days after service); only when the order equates it with issuance use `issuance`. A defined term such as "Acquisition Date" or "Order Date" is `event`. Prohibitions and other continuing duties get the order's term as their `duration` unless the clause states its own. Never compute calendar dates yourself, and never fill a blank: if the text says "within 30 days of January _, 2010", the deadline is null with a note.
6. **Anchor dates.** Fill `anchor_dates` only with dates printed in the text file (a stamped "ISSUED:" date, a judge's "SO ORDERED this ... day"). A court clerk's "Filed mm/dd/yy" page header is not an entry date: put it in `anchor_dates.filed` and leave `entry` null unless the judge's dated signature is printed. If the text does not show a date, use null. Set `is_proposed_or_unsigned` to true when the text has blank signature or date lines and no sign it was issued or entered.
7. **Term.** `term` is the order's own sunset clause. If there is none, use null. Also add the sunset clause as an obligation with category `term` so it is quoted.
8. **Quotes.** 40 to 400 characters, contiguous, copied exactly from the text file, taken from the operative words of the duty. To skip text inside a quote write ` [...] ` between two pieces that each appear in order. Line breaks and spacing in the source do not matter; words and punctuation do. If the PDF text is garbled at that spot, pick a clean nearby stretch of the same clause.
9. **Respondents.** Names exactly as written in the caption or the definitions. Give `state` (two-letter code) and `address` only when the text states a state of incorporation, principal place of business or address; otherwise null. Individuals named as defendants are included with entity_type individual.
10. **Who.** Use the order's own collective term ("Respondent", "Defendants", "Corporate Defendants") or the party name when a clause binds only one party.
11. **Confidence.** 0.9 or higher when the clause is plain. Lower it when cross-references, redactions or garbled text made you guess, and say why in `notes`.
12. **Tone.** Summaries describe what the order requires. They never say or imply that anyone has or has not complied, and never state as fact that a party broke the law: write "civil penalty of $X", not "penalty for violating the Act". When a clause offers alternatives, say "either ... or".
13. If `covers_only_some_parties` applies (the document settles with only some defendants), set it true and say which in `extraction.notes`.

## Check your work
Run `python3 -m pipeline.check_extracted <output_path>` from the repo root. It must print `OK` with every quote verified. Fix and re-run until it does. If a quote cannot be made to verify because the source text is damaged, lower that obligation's confidence, explain in `notes`, and leave it; do not invent text.
