# Export contract v1 (consumed by Priors)

`/exports/v1/manifest.json`: `schema_version`, `generated_at`, `files[]` with `path`, `count`, `sha256`.
`/exports/v1/obligations.ndjson.gz`: full snapshot each build, one record per obligation.

Record fields: `id` (stable), `record_type` (`order` | `agreement` | `merger_remedy`), `order_id`, `agency`, `order_title`, `order_date`, `order_url` (official source), `respondents[]` {`name_as_written`, `role`, `state`, `address`, `identifiers` {`cik`, `lei`, `uei`}}, `obligation` {`summary`, `category`, `due_date`, `term_end`, `status`, `status_as_of`, `evidence_url`}, `source_url`, `source_sha256`, `captured_at`, `confidence` (0 to 1), `page_url`, `updated_at`.
