# Architecture

## Shape
1. **Collect.** Fetch agency documents, hash (sha256), timestamp, and index them in `data/sources/`.
2. **Text.** Convert each PDF or HTML page to plain text in `data/text/`.
3. **Read.** A Claude batch session extracts obligations to `data/extracted/<order_id>.json`.
4. **Verify.** `pipeline/verify.py` confirms every quote exists in the source text. Failures block publication of that obligation.
5. **Clocks.** Relative terms ("within 60 days of entry", "for 20 years") become dates.
6. **Evidence.** Later agency pages, Federal Register notices and filings are matched to obligations.
7. **Build.** A static site and the `/exports/v1/` snapshot are written to `dist/` and deployed to Cloudflare static assets.

## Objects
`order`, `obligation`, `event`, `evidence`, plus respondents carried as written. Company matching belongs to the Priors lane.

## Status vocabulary (fixed)
Obligations: `not_yet_due`, `evidence_on_record`, `no_public_evidence`, `modified`, `ended_early`, `expired`.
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
