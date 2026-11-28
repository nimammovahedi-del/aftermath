"""Polite HTTP fetcher with an on-disk cache.

Rules (CLAUDE.md, ftc.gov robots.txt):
- identify the client honestly in the User-Agent;
- one request at a time, with a per-host delay (www.ftc.gov asks Crawl-delay: 5);
- retry 429 / 5xx / network errors with exponential backoff, honouring Retry-After;
- cache successful bodies under .cache/ keyed by a hash of the URL.

Standard library only (urllib), so the fetcher has no extra dependencies.
"""
from __future__ import annotations

import hashlib
import json
import os
import time
import urllib.error
import urllib.request
from dataclasses import dataclass, field
from datetime import datetime, timezone
from email.utils import parsedate_to_datetime
from urllib.parse import urlsplit

USER_AGENT = "aftermath-ledger-bot/0.1 (public-records research)"
DEFAULT_DELAY = 1.5
HOST_DELAYS = {"www.ftc.gov": 5.0, "ftc.gov": 5.0}
RETRY_STATUSES = {429, 500, 502, 503, 504}


class FetchError(Exception):
    pass


@dataclass
class Response:
    url: str
    status: int
    body: bytes
    headers: dict = field(default_factory=dict)
    fetched_at: str = ""
    from_cache: bool = False

    @property
    def ok(self) -> bool:
        return 200 <= self.status < 300

    def header(self, name: str) -> str | None:
        name = name.lower()
        for k, v in self.headers.items():
            if k.lower() == name:
                return v
        return None

    def text(self) -> str:
        return self.body.decode("utf-8", errors="replace")


def url_key(url: str) -> str:
    return hashlib.sha256(url.encode("utf-8")).hexdigest()


def utcnow_iso() -> str:
    return datetime.now(timezone.utc).replace(microsecond=0).isoformat().replace("+00:00", "Z")


def http_date_to_iso(value: str | None) -> str | None:
    if not value:
        return None
    try:
        d = parsedate_to_datetime(value)
    except (TypeError, ValueError):
        return None
    if d.tzinfo is None:
        d = d.replace(tzinfo=timezone.utc)
    return d.astimezone(timezone.utc).replace(microsecond=0).isoformat().replace("+00:00", "Z")


class Fetcher:
    def __init__(self, cache_dir: str = ".cache", user_agent: str = USER_AGENT,
                 host_delays: dict | None = None, default_delay: float = DEFAULT_DELAY,
                 timeout: float = 60.0, retries: int = 4, backoff: float = 10.0,
                 max_bytes: int = 80 * 1024 * 1024, sleep=time.sleep, opener=None,
                 log=print):
        self.cache_dir = cache_dir
        self.user_agent = user_agent
        self.host_delays = dict(HOST_DELAYS if host_delays is None else host_delays)
        self.default_delay = default_delay
        self.timeout = timeout
        self.retries = retries
        self.backoff = backoff
        self.max_bytes = max_bytes
        self._sleep = sleep
        self._open = opener or urllib.request.urlopen
        self._last: dict[str, float] = {}
        self.log = log
        self.requests_made = 0

    # cache -----------------------------------------------------------------
    def _paths(self, url: str) -> tuple[str, str]:
        k = url_key(url)
        d = os.path.join(self.cache_dir, k[:2])
        return os.path.join(d, k + ".body"), os.path.join(d, k + ".meta.json")

    def _cache_get(self, url: str, max_age: float | None) -> Response | None:
        body_p, meta_p = self._paths(url)
        if not (os.path.exists(body_p) and os.path.exists(meta_p)):
            return None
        with open(meta_p, encoding="utf-8") as f:
            meta = json.load(f)
        if max_age is not None and time.time() - meta.get("stored", 0) > max_age:
            return None
        with open(body_p, "rb") as f:
            body = f.read()
        return Response(url=url, status=meta["status"], body=body, headers=meta.get("headers", {}),
                        fetched_at=meta.get("fetched_at", ""), from_cache=True)

    def _cache_put(self, r: Response) -> None:
        body_p, meta_p = self._paths(r.url)
        os.makedirs(os.path.dirname(body_p), exist_ok=True)
        with open(body_p, "wb") as f:
            f.write(r.body)
        with open(meta_p, "w", encoding="utf-8") as f:
            json.dump({"url": r.url, "status": r.status, "headers": r.headers,
                       "fetched_at": r.fetched_at, "stored": time.time()}, f)

    # network ---------------------------------------------------------------
    def _wait_turn(self, host: str) -> None:
        delay = self.host_delays.get(host, self.default_delay)
        last = self._last.get(host)
        if last is not None:
            gap = time.monotonic() - last
            if gap < delay:
                self._sleep(delay - gap)

    def _once(self, url: str) -> Response:
        host = urlsplit(url).hostname or ""
        self._wait_turn(host)
        req = urllib.request.Request(url, headers={"User-Agent": self.user_agent,
                                                   "Accept": "*/*"})
        self.requests_made += 1
        try:
            with self._open(req, timeout=self.timeout) as resp:
                body = resp.read(self.max_bytes + 1)
                status = resp.status
                headers = dict(resp.headers.items())
                final_url = resp.geturl() if hasattr(resp, "geturl") else url
        except urllib.error.HTTPError as e:
            body = e.read() if hasattr(e, "read") else b""
            status = e.code
            headers = dict(e.headers.items()) if e.headers else {}
            final_url = url
        finally:
            self._last[host] = time.monotonic()
        if len(body) > self.max_bytes:
            raise FetchError(f"{url}: body larger than {self.max_bytes} bytes")
        if final_url != url:
            headers["X-Final-Url"] = final_url
        return Response(url=url, status=status, body=body, headers=headers, fetched_at=utcnow_iso())

    def get(self, url: str, use_cache: bool = True, max_age: float | None = None) -> Response:
        """GET a URL. Returns a Response for any final HTTP status (including 404).

        Raises FetchError only if every attempt failed with a network error or a
        retryable status.
        """
        if use_cache:
            hit = self._cache_get(url, max_age)
            if hit is not None:
                return hit
        last_err = None
        for attempt in range(self.retries + 1):
            try:
                r = self._once(url)
            except (urllib.error.URLError, TimeoutError, ConnectionError, OSError) as e:
                last_err = f"{type(e).__name__}: {e}"
                r = None
            if r is not None and r.status not in RETRY_STATUSES:
                if r.ok:
                    self._cache_put(r)
                return r
            if r is not None:
                last_err = f"HTTP {r.status}"
            if attempt == self.retries:
                break
            wait = self.backoff * (2 ** attempt)
            ra = r.header("Retry-After") if r is not None else None
            if ra and ra.strip().isdigit():
                wait = max(wait, min(float(ra), 600.0))
            self.log(f"  retry {attempt + 1}/{self.retries} for {url} after {last_err}; waiting {wait:.0f}s")
            self._sleep(wait)
        raise FetchError(f"{url}: gave up after {self.retries + 1} attempts ({last_err})")


class Robots:
    """robots.txt rules per host, fetched once through a Fetcher.

    A robots.txt that answers 401 or 403 disallows everything (urllib.robotparser's
    rule, the cautious reading); other 4xx allow everything; a network failure or 5xx
    disallows everything until a later run.
    """

    def __init__(self, fetcher: "Fetcher", user_agent: str = USER_AGENT):
        self.fetcher = fetcher
        self.agent = user_agent.split("/")[0]
        self._parsers: dict[str, object] = {}
        self.status: dict[str, object] = {}

    def parser(self, url: str):
        import urllib.robotparser
        parts = urlsplit(url)
        host = f"{parts.scheme}://{parts.netloc}"
        if host in self._parsers:
            return self._parsers[host]
        rp = urllib.robotparser.RobotFileParser()
        try:
            r = self.fetcher.get(host + "/robots.txt", use_cache=False)
            self.status[host] = r.status
            if r.status in (401, 403):
                rp.disallow_all = True
            elif 400 <= r.status < 500:
                rp.allow_all = True
            elif r.ok:
                rp.parse(r.text().splitlines())
            else:
                rp.disallow_all = True
        except FetchError as e:
            self.status[host] = f"error: {e}"[:200]
            rp.disallow_all = True
        self._parsers[host] = rp
        return rp

    def allowed(self, url: str) -> bool:
        return self.parser(url).can_fetch(self.agent, url)

    def crawl_delay(self, url: str) -> float | None:
        d = self.parser(url).crawl_delay(self.agent)
        return float(d) if d is not None else None
