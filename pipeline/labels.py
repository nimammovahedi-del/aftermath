"""Human-readable wording, loaded from site/labels.json (the one place it lives)."""
from __future__ import annotations

import json
from functools import lru_cache
from pathlib import Path

from . import schema

LABELS_PATH = Path(__file__).resolve().parent.parent / "site" / "labels.json"


@lru_cache(maxsize=None)
def load(path: str | None = None) -> dict:
    data = json.loads(Path(path or LABELS_PATH).read_text())
    missing = set(schema.OBLIGATION_STATUSES) - set(data["statuses"])
    extra = set(data["statuses"]) - set(schema.OBLIGATION_STATUSES)
    if missing or extra:
        raise ValueError(f"labels.json statuses must match the fixed vocabulary: missing {missing}, extra {extra}")
    return data


def status(key: str) -> dict:
    """{"label", "explanation"} for a status in the fixed vocabulary."""
    return load()["statuses"][key]


def display_state(key: str) -> dict:
    return load()["display_states"][key]


def span(amount: int, unit: str) -> str:
    one, many = load()["units"].get(unit, [unit, unit])
    return f"{amount} {one if amount == 1 else many}"
