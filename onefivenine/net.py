"""Proxy pool, per-proxy rate limiting and retrying HTTP fetcher.

Designed for polite scraping of sites that rate-limit per client IP.  Only the
standard library and ``requests`` are used.
"""
from __future__ import annotations

import email.utils
import math
import os
import threading
import time
from datetime import timezone
from typing import Any
from urllib.parse import urljoin, urlsplit

import requests

DEFAULT_UA = "s1d-labs scraper (https://github.com/s1d-labs)"
RETRYABLE_STATUSES = frozenset({403, 429, 503})
DEFAULT_MAX_COOLDOWN = 900.0


class RateLimiter:
    """Thread-safe spacing limiter using a monotonic clock.

    ``rate_per_s <= 0`` means unlimited (``acquire`` returns immediately).
    Concurrent callers reserve their own slot under a lock and only sleep
    outside the lock, so waiters do not serialize each other unnecessarily.
    """

    def __init__(self, rate_per_s: float):
        self.rate_per_s = float(rate_per_s)
        self._lock = threading.Lock()
        self._next_slot = 0.0

    def acquire(self) -> None:
        if self.rate_per_s <= 0:
            return
        interval = 1.0 / self.rate_per_s
        with self._lock:
            now = time.monotonic()
            slot = max(now, self._next_slot)
            self._next_slot = slot + interval
        delay = slot - time.monotonic()
        if delay > 0:
            time.sleep(delay)


def parse_retry_after(value: Any) -> float | None:
    """Parse a Retry-After header into non-negative seconds, or None."""
    if value is None:
        return None
    if isinstance(value, (int, float)):
        seconds = float(value)
        if math.isfinite(seconds) and seconds >= 0:
            return seconds
        return None
    text = str(value).strip()
    if not text:
        return None
    try:
        seconds = float(text)
    except ValueError:
        seconds = None
    if seconds is not None:
        if math.isfinite(seconds) and seconds >= 0:
            return seconds
        return None
    try:
        dt = email.utils.parsedate_to_datetime(text)
    except (TypeError, ValueError, IndexError):
        return None
    if dt is None:
        return None
    if dt.tzinfo is None:
        dt = dt.replace(tzinfo=timezone.utc)
    delta = dt.timestamp() - time.time()
    return max(0.0, delta)


class _ProxyState:
    __slots__ = (
        "proxy",
        "index",
        "requests",
        "ok",
        "rate_limited",
        "errors",
        "cooldown_until",
        "last_used",
        "rate_limit_streak",
    )

    def __init__(self, proxy: str | None, index: int):
        self.proxy = proxy
        self.index = index
        self.requests = 0
        self.ok = 0
        self.rate_limited = 0
        self.errors = 0
        self.cooldown_until = 0.0
        self.last_used = 0
        self.rate_limit_streak = 0


class ProxyPool:
    """Thread-safe pool of proxies (and/or the direct connection).

    ``proxies`` entries may be ``None``/empty (direct connection), ``host:port``
    or a full proxy URL such as ``http://user:pass@host:port``.

    ``acquire()`` returns a healthy proxy entry, preferring the least recently
    used one (round-robin under sequential load).  If every proxy is cooling
    down it waits on a condition variable until the earliest cooldown expires.
    """

    def __init__(
        self,
        proxies: list[str | None] | None = None,
        rate_per_s: float = 1.0,
        default_cooldown: float = 30.0,
        *,
        max_cooldown: float = DEFAULT_MAX_COOLDOWN,
        backoff_base: float = 2.0,
        error_cooldown: float | None = None,
    ):
        raw = list(proxies) if proxies else [None]
        if not raw:
            raw = [None]
        normalized: list[str | None] = []
        seen: set[str | None] = set()
        for entry in raw:
            if entry is None or str(entry).strip() == "":
                key: str | None = None
            else:
                key = str(entry).strip()
            if key not in seen:
                seen.add(key)
                normalized.append(key)

        self.rate_per_s = float(rate_per_s)
        self.default_cooldown = float(default_cooldown)
        self.max_cooldown = float(max_cooldown)
        self.backoff_base = float(backoff_base)
        if error_cooldown is None:
            # Errors get a noticeably shorter cooldown than rate limits.
            self.error_cooldown = min(self.default_cooldown / 2.0, 5.0)
        else:
            self.error_cooldown = float(error_cooldown)
        self.error_cooldown = max(0.0, min(self.error_cooldown, self.max_cooldown))

        self._cond = threading.Condition()
        self._states: list[_ProxyState] = [
            _ProxyState(p, i) for i, p in enumerate(normalized)
        ]
        self._by_key: dict[str | None, _ProxyState] = {
            s.proxy: s for s in self._states
        }
        self._seq = 0
        self._limiters: dict[str | None, RateLimiter] = {
            s.proxy: RateLimiter(self.rate_per_s) for s in self._states
        }

    @staticmethod
    def _norm(proxy: str | None) -> str | None:
        if proxy is None:
            return None
        text = str(proxy).strip()
        return text if text else None

    def acquire(self) -> str | None:
        """Return a healthy proxy entry (possibly ``None`` for direct)."""
        with self._cond:
            while True:
                now = time.monotonic()
                healthy = [s for s in self._states if s.cooldown_until <= now]
                if healthy:
                    self._seq += 1
                    state = min(healthy, key=lambda s: (s.last_used, s.index))
                    state.last_used = self._seq
                    state.requests += 1
                    return state.proxy
                earliest = min(s.cooldown_until for s in self._states)
                delay = earliest - now
                if delay > 0:
                    # Wait for the earliest cooldown, or a notify from a state
                    # change.  Spurious wakeups just re-check the loop.
                    self._cond.wait(timeout=delay)

    def limiter_for(self, proxy: str | None) -> RateLimiter:
        """Return the per-proxy rate limiter."""
        key = self._norm(proxy)
        with self._cond:
            limiter = self._limiters.get(key)
            if limiter is None:
                limiter = RateLimiter(self.rate_per_s)
                self._limiters[key] = limiter
            return limiter

    # Alias for readability in callers that prefer this name.
    get_limiter = limiter_for

    def mark_success(self, proxy: str | None) -> None:
        key = self._norm(proxy)
        with self._cond:
            state = self._by_key.get(key)
            if state is None:
                return
            state.ok += 1
            state.rate_limit_streak = 0
            state.cooldown_until = 0.0
            self._cond.notify_all()

    def mark_rate_limited(
        self, proxy: str | None, retry_after: float | str | None = None
    ) -> None:
        key = self._norm(proxy)
        retry = parse_retry_after(retry_after)
        with self._cond:
            state = self._by_key.get(key)
            if state is None:
                return
            now = time.monotonic()
            state.rate_limited += 1
            state.rate_limit_streak += 1
            if retry is not None:
                cooldown = retry
            else:
                exponent = min(state.rate_limit_streak - 1, 30)
                try:
                    cooldown = self.default_cooldown * (self.backoff_base ** exponent)
                except OverflowError:
                    cooldown = self.max_cooldown
            cooldown = max(0.0, min(float(cooldown), self.max_cooldown))
            state.cooldown_until = max(state.cooldown_until, now + cooldown)
            self._cond.notify_all()

    def mark_error(self, proxy: str | None) -> None:
        key = self._norm(proxy)
        with self._cond:
            state = self._by_key.get(key)
            if state is None:
                return
            now = time.monotonic()
            state.errors += 1
            cooldown = max(0.0, min(self.error_cooldown, self.max_cooldown))
            state.cooldown_until = max(state.cooldown_until, now + cooldown)
            self._cond.notify_all()

    def stats(self) -> dict[str, Any]:
        """Snapshot of per-proxy counters and global totals."""
        now_mono = time.monotonic()
        now_wall = time.time()
        with self._cond:
            proxies_out: dict[str, dict[str, Any]] = {}
            totals = {
                "requests": 0,
                "ok": 0,
                "rate_limited": 0,
                "errors": 0,
                "proxies": len(self._states),
                "healthy": 0,
            }
            for state in self._states:
                label = state.proxy if state.proxy is not None else "direct"
                remaining = max(0.0, state.cooldown_until - now_mono)
                proxies_out[label] = {
                    "requests": state.requests,
                    "ok": state.ok,
                    "rate_limited": state.rate_limited,
                    "errors": state.errors,
                    "cooldown_until": (now_wall + remaining) if remaining > 0 else 0.0,
                    "cooldown_remaining": remaining,
                    "rate_limit_streak": state.rate_limit_streak,
                }
                totals["requests"] += state.requests
                totals["ok"] += state.ok
                totals["rate_limited"] += state.rate_limited
                totals["errors"] += state.errors
                if remaining <= 0:
                    totals["healthy"] += 1
        return {"proxies": proxies_out, "totals": totals}


def proxy_url(proxy: str | None) -> str | None:
    """Return a scheme-qualified proxy URL, or None for direct."""
    if proxy is None:
        return None
    text = str(proxy).strip()
    if not text:
        return None
    if "://" not in text:
        text = "http://" + text
    return text


def proxy_dict(proxy: str | None) -> dict[str, str] | None:
    """Build a requests ``proxies`` mapping for a proxy entry."""
    url = proxy_url(proxy)
    if url is None:
        return None
    return {"http": url, "https": url}


class Fetcher:
    """Retrying GET fetcher with per-proxy sessions, rate limits and cooldowns."""

    def __init__(
        self,
        proxies: list[str | None] | ProxyPool | None = None,
        rate_per_s: float = 1.0,
        max_attempts: int = 5,
        timeout: float = 30,
        user_agent: str = DEFAULT_UA,
        backoff_base: float = 2.0,
        max_cooldown: float = DEFAULT_MAX_COOLDOWN,
        *,
        default_cooldown: float = 30.0,
        pool_connections: int = 10,
        pool_maxsize: int = 10,
        origin_ip: str | None = None,
        origin_host: str | None = None,
    ):
        # Optional origin-server mode: connect to the site's origin IP over
        # plain HTTP with the public Host header, bypassing Cloudflare (which
        # challenges datacenter/GitHub runner IPs). Canonical URLs returned by
        # get() keep the public https://<origin_host>/... form.
        self.origin_ip = (origin_ip if origin_ip is not None
                          else os.environ.get("ONEFIVENINE_ORIGIN_IP", "")).strip() or None
        self.origin_host = (origin_host if origin_host is not None
                            else os.environ.get("ONEFIVENINE_ORIGIN_HOST", "www.onefivenine.com")).strip() or "www.onefivenine.com"
        if isinstance(proxies, ProxyPool):
            self.pool = proxies
        else:
            self.pool = ProxyPool(
                proxies,
                rate_per_s=rate_per_s,
                default_cooldown=default_cooldown,
                max_cooldown=max_cooldown,
                backoff_base=backoff_base,
            )
        self.rate_per_s = float(rate_per_s)
        self.max_attempts = max(1, int(max_attempts))
        self.timeout = timeout
        self.user_agent = user_agent
        self.backoff_base = float(backoff_base)
        self.max_cooldown = float(max_cooldown)
        self.pool_connections = int(pool_connections)
        self.pool_maxsize = int(pool_maxsize)
        self._sessions: dict[tuple[int, str | None], requests.Session] = {}
        self._sessions_lock = threading.Lock()

    def _make_session(self, proxy: str | None) -> requests.Session:
        session = requests.Session()
        session.headers.update({"User-Agent": self.user_agent})
        adapter = requests.adapters.HTTPAdapter(
            pool_connections=self.pool_connections,
            pool_maxsize=self.pool_maxsize,
        )
        session.mount("http://", adapter)
        session.mount("https://", adapter)
        p_dict = proxy_dict(proxy)
        if p_dict is not None:
            session.proxies.update(p_dict)
        return session

    def _session_for(self, proxy: str | None) -> requests.Session:
        key = (threading.get_ident(), proxy)
        with self._sessions_lock:
            session = self._sessions.get(key)
            if session is None:
                session = self._make_session(proxy)
                self._sessions[key] = session
            return session

    def close(self) -> None:
        with self._sessions_lock:
            sessions = list(self._sessions.values())
            self._sessions.clear()
        for session in sessions:
            try:
                session.close()
            except Exception:
                pass

    @staticmethod
    def _response_text(response: Any) -> str | None:
        try:
            encoding = getattr(response, "encoding", None)
            if not encoding or str(encoding).lower() == "iso-8859-1":
                apparent = getattr(response, "apparent_encoding", None)
                if apparent:
                    try:
                        response.encoding = apparent
                    except Exception:
                        pass
        except Exception:
            pass
        try:
            return response.text
        except Exception:
            return None

    @staticmethod
    def _status(response: Any) -> int | None:
        status = getattr(response, "status_code", None)
        if status is None:
            status = getattr(response, "status", None)
        return status

    def stats(self) -> dict[str, Any]:
        return self.pool.stats()

    ORIGIN_HOSTS = frozenset({"www.onefivenine.com", "onefivenine.com"})

    def _fetch_origin(self, session: requests.Session, url: str):
        """Fetch url via the origin IP (HTTP + Host header), following
        same-site redirects ourselves and returning (response, canonical_url)."""
        p = urlsplit(url)
        cur = f"https://{self.origin_host}{p.path or '/'}"
        if p.query:
            cur += "?" + p.query
        response = None
        for _ in range(6):
            cp = urlsplit(cur)
            target = f"http://{self.origin_ip}{cp.path or '/'}"
            if cp.query:
                target += "?" + cp.query
            response = session.get(
                target, headers={"Host": self.origin_host},
                timeout=self.timeout, allow_redirects=False,
            )
            status = self._status(response)
            if status in (301, 302, 303, 307, 308):
                headers = getattr(response, "headers", None)
                loc = headers.get("Location") if headers is not None else None
                if not loc:
                    break
                nxt = urljoin(cur, loc)
                np = urlsplit(nxt)
                allowed = set(self.ORIGIN_HOSTS) | {self.origin_host.lower()}
                if (np.hostname or "").lower() not in allowed:
                    cur = nxt
                    break
                cur = f"https://{self.origin_host}{np.path or '/'}"
                if np.query:
                    cur += "?" + np.query
                continue
            break
        return response, cur

    def get(self, url: str) -> dict[str, Any]:
        start = time.monotonic()
        attempts = 0
        last_proxy: str | None = None
        last_status: int | None = None
        last_text: str | None = None
        last_url: str | None = None
        last_error: str | None = None
        use_origin = bool(self.origin_ip) and (
            (urlsplit(url).hostname or "").lower() in self.ORIGIN_HOSTS
        )

        while attempts < self.max_attempts:
            proxy = self.pool.acquire()
            last_proxy = proxy
            self.pool.limiter_for(proxy).acquire()
            attempts += 1
            session = self._session_for(proxy)

            if use_origin:
                try:
                    response, canonical = self._fetch_origin(session, url)
                except (requests.RequestException, TimeoutError, OSError) as exc:
                    last_status = None
                    last_text = None
                    last_url = None
                    last_error = f"{type(exc).__name__}: {exc}"
                    self.pool.mark_error(proxy)
                    continue
                status = self._status(response)
                text = self._response_text(response)
                final_url = canonical
            else:
                try:
                    response = session.get(url, timeout=self.timeout)
                except (requests.RequestException, TimeoutError, OSError) as exc:
                    last_status = None
                    last_text = None
                    last_url = None
                    last_error = f"{type(exc).__name__}: {exc}"
                    self.pool.mark_error(proxy)
                    continue
                status = self._status(response)
                text = self._response_text(response)
                final_url = getattr(response, "url", None) or url
            last_status = status
            last_text = text
            last_url = final_url

            if status in RETRYABLE_STATUSES:
                if status == 429:
                    headers = getattr(response, "headers", None)
                    retry_after = None
                    if headers is not None:
                        try:
                            retry_after = headers.get("Retry-After")
                        except Exception:
                            retry_after = None
                    self.pool.mark_rate_limited(proxy, retry_after=retry_after)
                else:
                    self.pool.mark_rate_limited(proxy)
                last_error = f"HTTP {status}"
                if attempts < self.max_attempts:
                    continue
                last_error = f"HTTP {status} after {attempts} attempts"
                break

            self.pool.mark_success(proxy)
            ok = text is not None and status is not None and status < 400
            if not ok:
                last_error = f"HTTP {status}" if status is not None else "no response"
            else:
                last_error = None
            break

        elapsed = time.monotonic() - start
        return {
            "ok": bool(
                last_error is None
                and last_text is not None
                and last_status is not None
                and last_status < 400
            ),
            "text": last_text,
            "final_url": last_url,
            "status": last_status,
            "proxy": last_proxy,
            "attempts": attempts,
            "elapsed": elapsed,
            "error": last_error,
        }
