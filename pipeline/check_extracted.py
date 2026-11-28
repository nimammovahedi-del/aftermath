"""Validate extracted order files and verify their quotes against the source text.

Usage: python3 -m pipeline.check_extracted FILE [FILE ...]
Exit code 0 when every file is well formed and every quote verifies.
"""
from __future__ import annotations
import json
import sys
from pathlib import Path

from . import schema, verify


def check(path: str) -> tuple[bool, dict]:
    order = json.loads(Path(path).read_text())
    errs = schema.validate(order)
    tp = order.get("text_path")
    if not tp or not Path(tp).exists():
        errs.append(f"text_path missing or not found: {tp!r}")
        return False, {"errors": errs}
    text = Path(tp).read_text(errors="replace")
    res = verify.verify_order(order, text)
    src = verify.normalise(text)
    for ob in order.get("obligations", []):
        q = verify.normalise(ob.get("quote", ""))
        if not ob["quote_verified"]:
            errs.append(f"obligation {ob.get('clause')}: quote not found in source")
        elif len(q) > 600:
            errs.append(f"obligation {ob.get('clause')}: quote too long ({len(q)} chars)")
        ob.pop("quote_verified", None)
    t = order.get("term")
    if t and t.get("quote") and not verify.find_quote(t["quote"], src):
        errs.append("term: quote not found in source")
    if not order.get("obligations"):
        errs.append("no obligations")
    res["errors"] = errs
    return not errs, res


def main(argv: list[str]) -> int:
    bad = 0
    for p in argv:
        try:
            ok, res = check(p)
        except Exception as e:  # malformed JSON and the like
            ok, res = False, {"errors": [f"{type(e).__name__}: {e}"]}
        if ok:
            print(f"OK   {p}  {res['verified']} quotes verified")
        else:
            bad += 1
            print(f"FAIL {p}")
            for e in res["errors"]:
                print(f"     {e}")
    return 1 if bad else 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
