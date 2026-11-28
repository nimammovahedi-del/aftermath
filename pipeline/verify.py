"""Quote verification: every obligation's quote must exist in the source text.

PDF text has line breaks, hyphenation and curly quotes in arbitrary places, so
both sides are normalised before comparing. A quote may contain " [...] " to
skip text; each piece must then appear, in order.
"""
from __future__ import annotations
import re
import unicodedata

_TRANS = str.maketrans({
    "‘": "'", "’": "'", "“": '"', "”": '"',
    "–": "-", "—": "-", " ": " ", "­": "",
})


def normalise(s: str) -> str:
    s = unicodedata.normalize("NFKC", s).translate(_TRANS)
    s = re.sub(r"\[\[Page \d+\]\]", " ", s)     # Federal Register page markers
    s = s.replace("``", '"').replace("''", '"')  # GPO plain-text quotation marks
    s = re.sub(r"-\s*\n\s*", "", s)          # words hyphenated across a line break
    s = re.sub(r"\s+", " ", s)
    return s.strip().lower()


def find_quote(quote: str, source_norm: str) -> bool:
    pos = 0
    for part in re.split(r"\s*\[\.\.\.\]\s*", quote):
        p = normalise(part)
        if not p:
            continue
        i = source_norm.find(p, pos)
        if i < 0:
            return False
        pos = i + len(p)
    return True


def verify_order(order: dict, source_text: str, min_len: int = 25) -> dict:
    """Mark each obligation verified or not. Returns counts."""
    src = normalise(source_text)
    ok = bad = 0
    for ob in order.get("obligations", []):
        q = ob.get("quote", "")
        good = len(normalise(q)) >= min_len and find_quote(q, src)
        ob["quote_verified"] = good
        ok += good
        bad += not good
    return {"verified": ok, "failed": bad, "rate": ok / (ok + bad) if ok + bad else 0.0}
