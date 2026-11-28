# Export contract v1 (consumed by Priors)

`/exports/v1/manifest.json`: `schema_version`, `generated_at`, `files[]` with `path`, `count`, `sha256`.
`/exports/v1/obligations.ndjson.gz`: full snapshot each build, one record per obligation.

Record fields: `id` (stable), `record_type` (`order` | `agreement` | `merger_remedy`), `order_id`, `agency`, `order_title`, `order_date`, `order_url` (official source), `respondents[]` {`name_as_written`, `role`, `state`, `address`, `identifiers` {`cik`, `lei`, `uei`}}, `obligation` {`summary`, `category`, `due_date`, `term_end`, `status`, `status_as_of`, `evidence_url`}, `source_url`, `source_sha256`, `captured_at`, `confidence` (0 to 1), `page_url`, `updated_at`.

Notes (v1, as built by `pipeline/build.py` and `pipeline/export.py`):
- `files[].path` is relative to the manifest. `schema_version` is the string `"1"`.
- `order_url` is the FTC case page; `source_url` is the order document itself.
- `order_date` is the issuance or entry date printed in the order. Added field `order_date_source` is `order`, `ftc_case_page` (the order prints no issuance date and the case page date was used), or null.
- Added fields `obligation.clause` and `obligation.proposed`. For a proposed or unsigned order that the catalog does not list as entered, `obligation.status` is null and `proposed` is true.
- `status_as_of` is the build date; `evidence_url` is null until evidence matching exists. `updated_at` is the extraction date.
- Records are sorted by `id`, keys sorted, and the gzip header carries no name or time, so the same data and build date give the same sha256.
