"""The /exports/v1/ snapshot for the Priors lane. Contract: docs/export-contract.md.

Output is deterministic: records sorted by id, keys sorted, compact JSON, and a
gzip header with no file name and mtime 0, so the sha256 of the data file only
changes when a record changes. (status_as_of is the build's --today date, or the
set-aside date for an order that was set aside, so a build on a different day
gives a different file.)
"""
from __future__ import annotations

import gzip
import hashlib
import io
import json
from pathlib import Path

SCHEMA_VERSION = "1"
DATA_FILE = "obligations.ndjson.gz"
RESPONDENT_KEYS = ("name_as_written", "role", "state", "address")
IDENTIFIER_KEYS = ("cik", "lei", "uei")


def respondent(r: dict) -> dict:
    out = {k: r.get(k) for k in RESPONDENT_KEYS}
    ids = r.get("identifiers") or {}
    out["identifiers"] = {k: ids.get(k) for k in IDENTIFIER_KEYS}
    # identifiers seen beyond the three named in the contract are carried, never dropped
    for k in sorted(ids):
        if k not in IDENTIFIER_KEYS:
            out["identifiers"][k] = ids[k]
    return out


def record(order: dict, ob: dict, base_url: str) -> dict:
    """One export record. `order` and `ob` are the build's page models."""
    return {
        "id": f"{order['order_id']}#{ob['clause']}",
        "record_type": order.get("record_type") or "order",
        "order_id": order["order_id"],
        "agency": order["agency"],
        "order_title": order["title"],
        "order_date": order["order_date"],
        "order_date_source": order["order_date_source"],
        "order_url": order["case_url"],
        "respondents": [respondent(r) for r in order["respondents"]],
        "obligation": {
            "clause": ob["clause"],
            "summary": ob["summary"],
            "category": ob["category"],
            "due_date": ob["due_date"],
            "term_end": ob["term_end"],
            "status": ob["status"],
            "status_as_of": ob["status_as_of"],
            "evidence_url": ob["evidence_url"],
            "proposed": order["proposed"],
        },
        "source_url": order["source_url"],
        "source_sha256": order["source_sha256"],
        "captured_at": order["captured_at"],
        "confidence": ob["confidence"],
        "page_url": f"{base_url.rstrip('/')}{order['path']}#{ob['anchor']}",
        "updated_at": order["updated_at"],
    }


def ndjson_gz(records: list[dict]) -> bytes:
    lines = [json.dumps(r, sort_keys=True, ensure_ascii=False, separators=(",", ":"))
             for r in sorted(records, key=lambda r: r["id"])]
    raw = ("\n".join(lines) + ("\n" if lines else "")).encode("utf-8")
    buf = io.BytesIO()
    with gzip.GzipFile(filename="", mode="wb", fileobj=buf, mtime=0, compresslevel=9) as gz:
        gz.write(raw)
    return buf.getvalue()


def write(out_dir: Path, records: list[dict], generated_at: str) -> dict:
    out_dir.mkdir(parents=True, exist_ok=True)
    data = ndjson_gz(records)
    (out_dir / DATA_FILE).write_bytes(data)
    manifest = {
        "schema_version": SCHEMA_VERSION,
        "generated_at": generated_at,
        "files": [{"path": DATA_FILE, "count": len(records), "sha256": hashlib.sha256(data).hexdigest()}],
    }
    (out_dir / "manifest.json").write_text(json.dumps(manifest, indent=2, sort_keys=True) + "\n")
    return manifest
