"""Run one collection stage with parameters from a JSON trigger file.

Used by .github/workflows/collect.yml:

    python3 -m pipeline.collect .github/triggers/collect.json

Trigger file fields:
  stage    "index" | "cases" | "docs" | "probe" | "doj_decrees" | "cpr"   (required)
  minutes  time budget for the stage (default 40)
  limit    max cases for "cases" (0 = no limit)
  slugs    list of case slugs for "cases" / "docs"
  filter   for "cases": {"date_from", "year_from", "year_to", "type_of_action"}
  skip_current  for "cases": skip cases already parsed at the index's last_updated
                (makes a long run resumable: push the same trigger again)
  all_cases  for "docs": every parsed case file
  filter   for "docs": {"date_from"} selects parsed case files by last_updated
  restart  for "index": discard a saved partial crawl
  refresh  for "docs": re-download documents already recorded
  kinds    for "docs": document kinds to download
  note     free text, ignored (change it to force a new run)
"""
from __future__ import annotations

import json
import sys

from . import ftc_case, ftc_docs, ftc_index, probe


def main(argv=None) -> int:
    argv = sys.argv[1:] if argv is None else argv
    with open(argv[0], encoding="utf-8") as f:
        p = json.load(f)
    stage = p["stage"]
    minutes = str(p.get("minutes", 40))
    print(f"stage={stage} params={json.dumps({k: v for k, v in p.items() if k != 'slugs'})} "
          f"slugs={len(p.get('slugs', []))}")
    if stage == "index":
        args = ["--minutes", minutes]
        if p.get("restart"):
            args.append("--restart")
        if p.get("max_pages"):
            args += ["--max-pages", str(p["max_pages"])]
        return ftc_index.main(args)
    if stage == "cases":
        args = ["--minutes", minutes, "--slugs", ",".join(p.get("slugs", []))]
        if p.get("limit"):
            args += ["--limit", str(p["limit"])]
        if p.get("filter"):
            args += ["--filter", json.dumps(p["filter"])]
        if p.get("skip_current"):
            args.append("--skip-current")
        return ftc_case.main(args)
    if stage == "docs":
        args = ["--minutes", minutes, "--slugs", ",".join(p.get("slugs", []))]
        if p.get("all_cases"):
            args.append("--all-cases")
        if p.get("filter"):
            args += ["--filter", json.dumps(p["filter"])]
        if p.get("refresh"):
            args.append("--refresh")
        if p.get("kinds"):
            args += ["--kinds", ",".join(p["kinds"])]
        return ftc_docs.main(args)
    if stage == "probe":
        return probe.main([argv[0]])
    print(f"unknown stage {stage!r}")
    return 2


if __name__ == "__main__":
    sys.exit(main())
