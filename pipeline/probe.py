"""Probe a short list of URLs from Actions and commit what came back, for reading.

Trigger: {"stage": "probe", "name": "<probe name>", "urls": [{"name": "fr_one", "url": "..."},
          {"name": "fr_text", "follow": {"from": "fr_one", "path": "results.0.raw_text_url"}}]}

Each URL is checked against its host's robots.txt first (pipeline.fetch.Robots);
disallowed URLs are recorded and not fetched. Bodies are saved, cut at
MAX_BODY bytes, to data/probes/<name>/<item>.body with a summary in
data/probes/<name>/summary.json (status, content type, size, sha256, a few
headers). PDF and other binary bodies are not saved, only summarised. Probe
output is raw, untrusted material for a person or session to read; nothing in
the pipeline reads it.
"""
from __future__ import annotations

import argparse
import hashlib
import json
import os
import sys

from .fetch import Fetcher, FetchError, Robots
from .ftc_common import DATA_DIR, write_if_changed

MAX_BODY = 400_000
KEEP_HEADERS = ("content-type", "content-length", "last-modified", "server", "x-final-url", "retry-after",
                "content-disposition")


def dig(obj, path: str):
    for part in path.split("."):
        if isinstance(obj, list):
            obj = obj[int(part)] if part.lstrip("-").isdigit() and len(obj) > abs(int(part)) else None
        elif isinstance(obj, dict):
            obj = obj.get(part)
        else:
            return None
        if obj is None:
            return None
    return obj


def is_texty(ctype: str, body: bytes) -> bool:
    if body.startswith(b"%PDF") or body[:4] in (b"PK\x03\x04",) or b"\x00" in body[:2000]:
        return False
    return not ctype or any(t in ctype for t in ("text", "json", "xml", "csv", "javascript"))


def run(fetcher: Fetcher, name: str, items: list[dict], out_root: str, log=print) -> dict:
    """Items may set "save": false to keep only the summary (pages under someone else's
    licence, read once in the Actions log or locally, should not be committed)."""
    robots = Robots(fetcher)
    out_dir = os.path.join(out_root, name)
    os.makedirs(out_dir, exist_ok=True)
    bodies: dict[str, bytes] = {}
    summary = []
    for it in items:
        url = it.get("url")
        if not url and it.get("follow"):
            src = bodies.get(it["follow"]["from"])
            try:
                url = dig(json.loads(src), it["follow"]["path"]) if src else None
            except ValueError:
                url = None
            if not isinstance(url, str):
                summary.append({"name": it["name"], "error": "follow found no url"})
                continue
        rec = {"name": it["name"], "url": url}
        if not robots.allowed(url):
            rec["robots"] = "disallowed"
            summary.append(rec)
            log(f"{it['name']}: disallowed by robots.txt")
            continue
        try:
            r = fetcher.get(url, use_cache=False)
        except FetchError as e:
            rec["error"] = str(e)[:300]
            summary.append(rec)
            continue
        ctype = (r.header("Content-Type") or "").lower()
        rec.update(status=r.status, bytes=len(r.body), sha256=hashlib.sha256(r.body).hexdigest(),
                   fetched_at=r.fetched_at,
                   headers={k.lower(): v for k, v in r.headers.items() if k.lower() in KEEP_HEADERS})
        bodies[it["name"]] = r.body
        if is_texty(ctype, r.body) and it.get("save", True):
            body = r.body[:MAX_BODY]
            rec["saved_bytes"] = len(body)
            with open(os.path.join(out_dir, it["name"] + ".body"), "wb") as f:
                f.write(body)
        else:
            rec["saved_bytes"] = 0
        summary.append(rec)
        log(f"{it['name']}: {r.status} {ctype} {len(r.body)} bytes")
    res = {"name": name, "robots": robots.status, "items": summary}
    write_if_changed(os.path.join(out_dir, "summary.json"), json.dumps(res, indent=1, sort_keys=True) + "\n")
    return {"items": len(summary), "robots": robots.status}


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("trigger")
    a = ap.parse_args(argv)
    with open(a.trigger, encoding="utf-8") as f:
        p = json.load(f)
    print(json.dumps(run(Fetcher(), p["name"], p["urls"], os.path.join(DATA_DIR, "probes"))))
    return 0


if __name__ == "__main__":
    sys.exit(main())
