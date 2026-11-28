"""Shared helpers for the FTC collectors."""
from __future__ import annotations

import json
import os
import re
from urllib.parse import urljoin, urlsplit

from bs4 import BeautifulSoup, Tag

BASE = "https://www.ftc.gov"
CASES_PREFIX = "/legal-library/browse/cases-proceedings/"
DATA_DIR = os.environ.get("AFTERMATH_DATA", "data")


def src_dir() -> str:
    return os.path.join(DATA_DIR, "sources", "ftc")


def soup(html: str | bytes) -> BeautifulSoup:
    if isinstance(html, bytes):
        html = html.decode("utf-8", errors="replace")
    return BeautifulSoup(html, "html.parser")


def clean(s: str | None) -> str:
    return re.sub(r"\s+", " ", (s or "").replace("\xa0", " ")).strip()


def absolute(href: str) -> str:
    return urljoin(BASE + "/", href.strip())


def slug_from_url(url: str) -> str:
    path = urlsplit(url).path
    if CASES_PREFIX in path:
        path = path.split(CASES_PREFIX, 1)[1]
    return path.strip("/").replace("/", "--")


def iso_date(time_tag: Tag | None) -> str | None:
    if time_tag is None:
        return None
    dt = time_tag.get("datetime") or ""
    m = re.match(r"(\d{4}-\d{2}-\d{2})", dt)
    return m.group(1) if m else None


def field(node: Tag, name: str) -> Tag | None:
    """The first Drupal field wrapper `field--name-<name>` inside node."""
    return node.find(class_=f"field--name-{name}")


def field_items(node: Tag, name: str) -> list[str]:
    f = field(node, name)
    if f is None:
        return []
    out = []
    for it in f.find_all(class_="field__item"):
        if it.find(class_="field__item"):
            continue  # nested wrapper
        t = clean(it.get_text(" "))
        if t:
            out.append(t)
    return out


def paragraphs_text(node: Tag | None) -> str:
    if node is None:
        return ""
    ps = node.find_all(["p", "li"])
    if ps:
        parts = [clean(p.get_text(" ")) for p in ps]
        return "\n\n".join(p for p in parts if p)
    return clean(node.get_text(" "))


def dumps(obj) -> str:
    return json.dumps(obj, ensure_ascii=False, sort_keys=True)


def write_if_changed(path: str, text: str) -> bool:
    if os.path.exists(path):
        with open(path, encoding="utf-8") as f:
            if f.read() == text:
                return False
    os.makedirs(os.path.dirname(path) or ".", exist_ok=True)
    tmp = path + ".tmp"
    with open(tmp, "w", encoding="utf-8") as f:
        f.write(text)
    os.replace(tmp, path)
    return True


def read_jsonl(path: str) -> list[dict]:
    if not os.path.exists(path):
        return []
    with open(path, encoding="utf-8") as f:
        return [json.loads(line) for line in f if line.strip()]


def jsonl_text(rows: list[dict]) -> str:
    return "".join(dumps(r) + "\n" for r in rows)
