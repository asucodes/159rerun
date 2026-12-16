from __future__ import annotations

import email.utils
import threading
import time
from concurrent.futures import ThreadPoolExecutor

import pytest
import requests

from onefivenine import net
from onefivenine.net import (
    Fetcher,
    ProxyPool,
    RateLimiter,
    parse_retry_after,
    proxy_dict,
)


class FakeClock:
    def __init__(self):
        self.now = 0.0
        self.sleeps: list[float] = []

    def monotonic(self):
        return self.now

    def sleep(self, seconds):
        self.sleeps.append(seconds)
        self.now += seconds


class FakeResponse:
    def __init__(self, status_code=200, text="<html>ok</html>", url="http://x/final", headers=None):
        self.status_code = status_code
        self.text = text
        self.url = url
        self.headers = headers or {}
        self.encoding = "utf-8"
        self.apparent_encoding = "utf-8"


class FakeSession:
    def __init__(self, outcomes=None):
        self.outcomes = list(outcomes or [])
        self.calls = []
        self.closed = False

    def get(self, url, timeout=None):
        self.calls.append((url, timeout))
        outcome = self.outcomes.pop(0)
        if isinstance(outcome, BaseException):
            raise outcome
        return outcome

    def close(self):
        self.closed = True


# --- RateLimiter ---------------------------------------------------------


def test_rate_limiter_unlimited_never_sleeps(monkeypatch):
    clock = FakeClock()
    monkeypatch.setattr(net, "time", clock)
    limiter = RateLimiter(0)
    for _ in range(5):
        limiter.acquire()
    assert clock.sleeps == []

    limiter = RateLimiter(-2)
    limiter.acquire()
    assert clock.sleeps == []


def test_rate_limiter_spacing_with_fake_clock(monkeypatch):
    clock = FakeClock()
    monkeypatch.setattr(net, "time", clock)
    limiter = RateLimiter(2.0)  # 0.5s between requests
    limiter.acquire()
    limiter.acquire()
    limiter.acquire()
    assert clock.sleeps == pytest.approx([0.5, 0.5])
    assert clock.now == pytest.approx(1.0)


def test_rate_limiter_multithreaded():
    limiter = RateLimiter(100.0)  # 10ms spacing
    start = time.monotonic()

    def worker():
        for _ in range(3):
            limiter.acquire()

    with ThreadPoolExecutor(max_workers=4) as ex:
        list(ex.map(lambda _: worker(), range(4)))
    elapsed = time.monotonic() - start
    # 12 acquisitions span 11 intervals = 0.11s; allow scheduler slack.
    assert elapsed >= 0.08
    assert elapsed < 2.0


# --- ProxyPool -----------------------------------------------------------


def test_proxy_pool_direct_default():
    pool = ProxyPool([], rate_per_s=0)
    assert pool.acquire() is None
    pool.mark_success(None)
    stats = pool.stats()
    assert "direct" in stats["proxies"]
    assert stats["proxies"]["direct"]["requests"] == 1
    assert stats["proxies"]["direct"]["ok"] == 1
    assert stats["totals"]["requests"] == 1
    assert stats["totals"]["healthy"] == 1


def test_proxy_pool_lru_round_robin_and_cooldown_skip():
    pool = ProxyPool(["p1", "p2", "p3", "", "p1"], rate_per_s=0, default_cooldown=1.0)
    assert pool.acquire() == "p1"
    assert pool.acquire() == "p2"
    assert pool.acquire() == "p3"
    assert pool.acquire() is None  # empty string normalized to direct
    assert pool.acquire() == "p1"
    assert len(pool.stats()["proxies"]) == 4  # duplicates/normalization

    pool.mark_rate_limited("p2", retry_after=0.05)
    seen = [pool.acquire() for _ in range(4)]
    assert "p2" not in seen
    assert set(seen) <= {"p1", "p3", None}
    st = pool.stats()
    assert st["proxies"]["p2"]["rate_limited"] == 1
    assert st["proxies"]["p2"]["cooldown_remaining"] > 0
    assert st["totals"]["healthy"] == 3


def test_proxy_pool_waits_for_earliest_cooldown():
    pool = ProxyPool(["p1", "p2"], rate_per_s=0, default_cooldown=1.0)
    pool.mark_rate_limited("p1", retry_after=0.05)
    pool.mark_rate_limited("p2", retry_after=0.06)
    start = time.monotonic()
    proxy = pool.acquire()
    elapsed = time.monotonic() - start
    assert proxy == "p1"
    assert elapsed >= 0.03
    assert elapsed < 1.0


def test_proxy_pool_exponential_cooldown_cap_and_success_reset():
    pool = ProxyPool(
        ["p1"], rate_per_s=0, default_cooldown=0.02, max_cooldown=0.05, backoff_base=2.0
    )
    pool.mark_rate_limited("p1")
    first = pool.stats()["proxies"]["p1"]["cooldown_remaining"]
    pool.mark_rate_limited("p1")
    second = pool.stats()["proxies"]["p1"]["cooldown_remaining"]
    pool.mark_rate_limited("p1")
    third = pool.stats()["proxies"]["p1"]["cooldown_remaining"]
    assert 0 < first <= 0.021
    assert second >= first
    assert third <= 0.051
    assert pool.stats()["proxies"]["p1"]["rate_limit_streak"] == 3

    pool.mark_success("p1")
    st = pool.stats()["proxies"]["p1"]
    assert st["cooldown_remaining"] == 0
    assert st["rate_limit_streak"] == 0
    assert st["ok"] == 1
    assert pool.acquire() == "p1"


def test_proxy_pool_mark_error_smaller_than_rate_limit_cooldown():
    pool = ProxyPool(["p1", "p2"], rate_per_s=0, default_cooldown=10.0)
    pool.mark_error("p1")
    pool.mark_rate_limited("p2")
    st = pool.stats()["proxies"]
    assert 0 < st["p1"]["cooldown_remaining"] < 5.1
    assert st["p2"]["cooldown_remaining"] > st["p1"]["cooldown_remaining"]
    assert st["p1"]["errors"] == 1
    assert st["p2"]["rate_limited"] == 1


def test_proxy_pool_thread_safe_balanced_selection():
    pool = ProxyPool(["a", "b"], rate_per_s=0)

    def take(_):
        return pool.acquire()

    with ThreadPoolExecutor(max_workers=20) as ex:
        results = list(ex.map(take, range(20)))
    assert results.count("a") == 10
    assert results.count("b") == 10
    assert pool.stats()["totals"]["requests"] == 20


def test_proxy_pool_unknown_mark_is_ignored():
    pool = ProxyPool(["a"], rate_per_s=0)
    pool.mark_success("nope")
    pool.mark_rate_limited("nope", retry_after=5)
    pool.mark_error("nope")
    assert pool.stats()["totals"]["requests"] == 0
    assert pool.stats()["totals"]["rate_limited"] == 0
    assert pool.stats()["totals"]["errors"] == 0


def test_parse_retry_after_numeric_and_http_date():
    assert parse_retry_after("12") == 12.0
    assert parse_retry_after("1.5") == 1.5
    assert parse_retry_after("0") == 0.0
    assert parse_retry_after("-3") is None
    assert parse_retry_after("garbage") is None
    assert parse_retry_after(None) is None
    header = email.utils.formatdate(time.time() + 10, usegmt=True)
    parsed = parse_retry_after(header)
    assert parsed is not None and 4 <= parsed <= 15


def test_proxy_dict_formats():
    assert proxy_dict(None) is None
    assert proxy_dict("") is None
    assert proxy_dict("1.2.3.4:8080") == {
        "http": "http://1.2.3.4:8080",
        "https": "http://1.2.3.4:8080",
    }
    url = "http://user:pass@1.2.3.4:8080"
    assert proxy_dict(url) == {"http": url, "https": url}


# --- Fetcher -------------------------------------------------------------


def test_fetcher_session_configuration_and_reuse():
    f = Fetcher(
        proxies=["http://user:pass@1.2.3.4:8080", None],
        rate_per_s=0,
        timeout=7,
        user_agent="test-agent",
    )
    p = "http://user:pass@1.2.3.4:8080"
    s1 = f._session_for(p)
    s2 = f._session_for(p)
    assert s1 is s2
    assert s1.headers["User-Agent"] == "test-agent"
    assert s1.proxies["http"] == p
    assert s1.proxies["https"] == p
    adapter = s1.get_adapter("https://example.com")
    assert adapter._pool_connections == f.pool_connections
    assert adapter._pool_maxsize == f.pool_maxsize

    direct = f._session_for(None)
    assert direct is not s1
    assert direct.headers["User-Agent"] == "test-agent"
    assert not direct.proxies
    f.close()
    assert s1 is not None


def test_fetcher_retries_429_with_retry_after_and_rotates_proxy():
    p1 = "http://10.0.0.1:8080"
    p2 = "http://10.0.0.2:8080"
    f = Fetcher(proxies=[p1, p2], rate_per_s=0, max_attempts=3, timeout=12)
    sessions = {
        p1: FakeSession([FakeResponse(429, "slow down", headers={"Retry-After": "0.05"})]),
        p2: FakeSession([FakeResponse(200, "good", url="http://x/good")]),
    }
    created = []

    def make_session(proxy):
        created.append(proxy)
        return sessions[proxy]

    f._make_session = make_session
    res = f.get("http://x/start")
    assert res["ok"] is True
    assert res["status"] == 200
    assert res["text"] == "good"
    assert res["final_url"] == "http://x/good"
    assert res["proxy"] == p2
    assert res["attempts"] == 2
    assert res["error"] is None
    assert res["elapsed"] < 1.0
    assert sessions[p1].calls == [("http://x/start", 12)]
    assert sessions[p2].calls == [("http://x/start", 12)]
    assert created == [p1, p2]

    st = f.stats()
    assert st["proxies"][p1]["rate_limited"] == 1
    assert st["proxies"][p1]["cooldown_remaining"] > 0
    assert st["proxies"][p2]["ok"] == 1
    assert st["totals"]["requests"] == 2


@pytest.mark.parametrize("status", [403, 503])
def test_fetcher_retries_403_and_503_then_succeeds(status):
    f = Fetcher(proxies=[None], rate_per_s=0, max_attempts=3, default_cooldown=0.02)
    fake = FakeSession([FakeResponse(status), FakeResponse(200, "ok")])
    f._make_session = lambda proxy: fake
    res = f.get("http://x/page")
    assert res["ok"] is True
    assert res["status"] == 200
    assert res["attempts"] == 2
    assert res["proxy"] is None
    assert len(fake.calls) == 2
    assert f.stats()["proxies"]["direct"]["rate_limited"] == 1


def test_fetcher_retries_connection_errors_then_succeeds():
    f = Fetcher(proxies=[None], rate_per_s=0, max_attempts=4, default_cooldown=0.01)
    fake = FakeSession(
        [
            requests.ConnectionError("boom"),
            requests.Timeout("slow"),
            FakeResponse(200, "recovered"),
        ]
    )
    f._make_session = lambda proxy: fake
    res = f.get("http://x/retry")
    assert res["ok"] is True
    assert res["text"] == "recovered"
    assert res["attempts"] == 3
    assert res["status"] == 200
    assert res["elapsed"] < 1.0
    st = f.stats()["proxies"]["direct"]
    assert st["errors"] == 2
    assert st["ok"] == 1
    assert len(fake.calls) == 3


def test_fetcher_exhausted_connection_errors_returns_failure():
    f = Fetcher(proxies=[None], rate_per_s=0, max_attempts=3, default_cooldown=0.01)
    fake = FakeSession(
        [requests.ConnectionError("boom1"), requests.Timeout("boom2"), requests.ConnectionError("boom3")]
    )
    f._make_session = lambda proxy: fake
    res = f.get("http://x/dead")
    assert res["ok"] is False
    assert res["status"] is None
    assert res["text"] is None
    assert res["final_url"] is None
    assert res["proxy"] is None
    assert res["attempts"] == 3
    assert "boom3" in res["error"]
    assert f.stats()["proxies"]["direct"]["errors"] == 3


def test_fetcher_does_not_retry_other_4xx():
    f = Fetcher(proxies=[None], rate_per_s=0, max_attempts=5)
    fake = FakeSession([FakeResponse(404, "missing", url="http://x/404")])
    f._make_session = lambda proxy: fake
    res = f.get("http://x/missing")
    assert res["ok"] is False
    assert res["status"] == 404
    assert res["text"] == "missing"
    assert res["final_url"] == "http://x/404"
    assert res["attempts"] == 1
    assert res["error"] == "HTTP 404"
    assert len(fake.calls) == 1


def test_fetcher_429_exhaustion_honors_retry_after():
    f = Fetcher(proxies=[None], rate_per_s=0, max_attempts=2, default_cooldown=30)
    fake = FakeSession(
        [
            FakeResponse(429, "one", headers={"Retry-After": "0.03"}),
            FakeResponse(429, "two", headers={"Retry-After": "0.03"}),
        ]
    )
    f._make_session = lambda proxy: fake
    res = f.get("http://x/limited")
    assert res["ok"] is False
    assert res["status"] == 429
    assert res["text"] == "two"
    assert res["attempts"] == 2
    assert res["error"] == "HTTP 429 after 2 attempts"
    # The Retry-After=0.03 cooldown is honored between attempts, overriding
    # the 30s default exponential cooldown.
    assert 0.015 <= res["elapsed"] < 1.0
    assert f.stats()["proxies"]["direct"]["rate_limited"] == 2


def test_fetcher_respects_per_proxy_rate_limiter(monkeypatch):
    clock = FakeClock()
    monkeypatch.setattr(net, "time", clock)
    f = Fetcher(proxies=["p1"], rate_per_s=2.0, max_attempts=1)
    fake = FakeSession([FakeResponse(200, "a"), FakeResponse(200, "b")])
    f._make_session = lambda proxy: fake
    assert f.get("http://x/1")["ok"] is True
    assert f.get("http://x/2")["ok"] is True
    assert clock.sleeps == pytest.approx([0.5])


def test_fetcher_reuses_session_across_calls_and_respects_thread_key():
    p = "http://10.0.0.1:8080"
    f = Fetcher(proxies=[p], rate_per_s=0)
    fake1 = FakeSession([FakeResponse(200, "one"), FakeResponse(200, "two")])
    made = []

    def make_session(proxy):
        made.append(proxy)
        return fake1

    f._make_session = make_session
    assert f.get("http://x/1")["text"] == "one"
    assert f.get("http://x/2")["text"] == "two"
    assert made == [p]
    assert len(fake1.calls) == 2
    f.close()
    assert fake1.closed is True
