# Aftermath: rules for anyone working in this repo

## Hard rules
- **Budget is $0.** Free data and free tiers only. Never buy a court document (no PACER purchases, no paid CourtListener tier).
- **No AI at runtime and no API key.** Obligation extraction is done in batch by Claude sessions and committed as JSON under `data/extracted/`. The site only renders committed data.
- **Stay under Cloudflare free-tier limits** (account: capytime). The site is fully pre-rendered static files. No page view may trigger a D1 query. See the read budget in `docs/architecture.md`.
- **Every claim cites an official record.** Each obligation carries a verbatim quote that code has verified exists in the source text. Unverified quotes never publish.
- **Neutral status wording.** "No public evidence" must never read as "breach". Use only the fixed status vocabulary in `docs/architecture.md`.
- **Same wording for every administration.**

## Layout
- `pipeline/` Python collectors, text extraction, quote verification, clocks, export, site build.
- `data/` committed data: `sources/` (document index with hashes), `text/` (extracted text), `extracted/` (obligations JSON).
- `site/` templates and static assets. Build output goes to `dist/` (not committed).

## Hand-off to the company record lane (Priors)
The build writes `dist/exports/v1/manifest.json` plus gzipped NDJSON, a full snapshot each build, one record per obligation. Do not change field names without a `schema_version` bump. Contract is in `docs/export-contract.md`. Priors owns company matching; this repo carries names as written plus any identifiers seen.

## Conventions
- IDs are stable and never reused: `ftc-<docket-or-matter>`, obligation `<order_id>#<clause>`.
- Fetch politely: one request at a time per host, 1s+ delay, cache by URL hash, identify the client in the User-Agent.
