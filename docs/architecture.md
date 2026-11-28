# Architecture

## Shape
1. **Collect.** Fetch agency documents, hash (sha256), timestamp, and index them in `data/sources/`.
2. **Text.** Convert each PDF or HTML page to plain text in `data/text/`.
3. **Read.** A Claude batch session extracts obligations to `data/extracted/<order_id>.json`.
4. **Verify.** `pipeline/verify.py` confirms every quote exists in the source text. Failures block publication of that obligation.
5. **Clocks.** Relative terms ("within 60 days of entry", "for 20 years") become dates.
6. **Evidence.** Later agency pages, Federal Register notices and filings are matched to obligations.
7. **Build.** A static site and the `/exports/v1/` snapshot are written to `dist/` and deployed to Cloudflare static assets.

## FTC collection files
- `data/sources/ftc/cases.jsonl` index of every case; `cases/<slug>.json` one parsed case page with its timeline.
- `data/sources/ftc/docs.jsonl` downloaded documents (kinds order, order_modification, proposed_order, petition, interim_order) with sha256 and text path; PDFs are not committed.
- `data/sources/ftc/orders.jsonl` (`python3 -m pipeline.ftc_orders`) one row per operative order instrument, with status `entered | proposed | unknown`, the scored signals behind it, and links to modifications, petitions and interim orders. See the module docstring for the rules.
- `data/batches/ftc/batch-NNNN.json` (`python3 -m pipeline.make_batches`) reading batches for model readers.

## Objects
`order`, `obligation`, `event`, `evidence`, plus respondents carried as written. Company matching belongs to the Priors lane.

## Status vocabulary (fixed)
Obligations: `not_yet_due`, `due_date_unknown`, `in_force`, `evidence_on_record`, `no_public_evidence`, `modified`, `ended_early`, `expired`.
- `not_yet_due`: a computed due date that is today or later. `due_date_unknown`: a deadline counted from a date or event that is not public (effective, service, event, closing, or entry with no date).
- `in_force`: a continuing duty (no deadline; a prohibition, the term clause, or any duty with a duration) whose end has not come or cannot be computed. It says nothing about whether the duty is being followed.
- `no_public_evidence`: a computed due date has passed, or a one-time duty has neither deadline nor duration, and no public record of completion is on file.
- `ended_early`: the whole order was set aside or vacated by a later order listed on the case page.
- Precedence in `pipeline.clocks.status`: override (`modified`, `ended_early`), `expired`, `evidence_on_record`, deadline cases, `in_force`, `no_public_evidence`. Proposed orders get no status (a display state only).
Merger remedy outcomes: `operating_under_buyer`, `resold`, `closed`, `buyer_bankrupt`, `reacquired`, `unknown`.
Agreements: `active`, `extended`, `breach_declared`, `dismissed_on_time`, `ended_early`, `converted_to_plea`.

## Cloudflare read budget (free tier, account capytime)
| Resource | Free limit | Aftermath use |
|---|---|---|
| Static asset requests | Unlimited, free | All page views, search index, exports |
| Worker invocations | 100,000 a day | 0 for page views (static assets are served without invoking a Worker) |
| D1 rows read | 5,000,000 a day | 0 at runtime. D1 is not used by the site |
| D1 rows written | 100,000 a day | 0 |
| Static files per deployment | 20,000 files, 25 MB each | Order pages are capped below this; long-tail records are grouped into shard files if the count nears the cap |

Rule: any new feature that needs a live read must be added to this table with a worst-case daily number before it ships.
