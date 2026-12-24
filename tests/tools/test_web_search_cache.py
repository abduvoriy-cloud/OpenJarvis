"""Tests for the web-search result cache and failure cooldown.

Both exist for latency, and both were measured on the real host: a repeated
question cost a full round-trip, and keyless You.com rate-limits every other
call, failing after 5.7-6.8 s with a 31-character error string.
"""

from __future__ import annotations

from openjarvis.tools.web_search import (
    CACHE_TTL_SECONDS,
    FAILURE_COOLDOWN_SECONDS,
    WebSearchTool,
    _FailureCooldown,
    _ResultCache,
)
from openjarvis.core.types import ToolResult


# ---------------------------------------------------------------------------
# _ResultCache
# ---------------------------------------------------------------------------


def test_cache_returns_a_stored_value():
    cache = _ResultCache(ttl=60)
    cache.put("k", "value")

    assert cache.get("k") == "value"


def test_cache_misses_an_unknown_key():
    assert _ResultCache(ttl=60).get("nope") is None


def test_cache_expires_after_the_ttl():
    cache = _ResultCache(ttl=10)
    cache.put("k", "value", now=0.0)

    assert cache.get("k", now=9.9) == "value"
    assert cache.get("k", now=10.1) is None


def test_an_expired_entry_is_evicted_not_just_hidden():
    cache = _ResultCache(ttl=5)
    cache.put("k", "value", now=0.0)
    cache.get("k", now=100.0)

    assert cache._entries == {}


def test_cache_is_bounded():
    cache = _ResultCache(ttl=60, max_entries=3)
    for i in range(10):
        cache.put(f"k{i}", i)

    assert len(cache._entries) == 3
    # The oldest were dropped, the newest kept.
    assert cache.get("k9") == 9
    assert cache.get("k0") is None


def test_cache_key_normalises_case_and_whitespace():
    a = _ResultCache.key("  Who   Won  ", 5, "youcom")
    b = _ResultCache.key("who won", 5, "youcom")

    assert a == b


def test_cache_key_includes_engine_and_limit():
    base = _ResultCache.key("q", 5, "youcom")

    assert base != _ResultCache.key("q", 5, "tavily")
    assert base != _ResultCache.key("q", 3, "youcom")


def test_cache_can_be_cleared():
    cache = _ResultCache(ttl=60)
    cache.put("k", "v")
    cache.clear()

    assert cache.get("k") is None


# ---------------------------------------------------------------------------
# _FailureCooldown
# ---------------------------------------------------------------------------


def test_an_engine_that_never_failed_is_not_cooling():
    assert _FailureCooldown(cooldown=60).is_cooling("youcom") is False


def test_a_failure_puts_the_engine_in_cooldown():
    cd = _FailureCooldown(cooldown=60)
    cd.record_failure("youcom", now=0.0)

    assert cd.is_cooling("youcom", now=1.0) is True


def test_the_cooldown_expires():
    cd = _FailureCooldown(cooldown=30)
    cd.record_failure("youcom", now=0.0)

    assert cd.is_cooling("youcom", now=31.0) is False


def test_a_success_clears_the_cooldown():
    cd = _FailureCooldown(cooldown=60)
    cd.record_failure("youcom", now=0.0)
    cd.record_success("youcom")

    assert cd.is_cooling("youcom", now=1.0) is False


def test_cooldowns_are_per_engine():
    cd = _FailureCooldown(cooldown=60)
    cd.record_failure("youcom", now=0.0)

    assert cd.is_cooling("tavily", now=1.0) is False


def test_the_defaults_are_short_enough_to_be_safe():
    assert 10 <= CACHE_TTL_SECONDS <= 600
    assert 10 <= FAILURE_COOLDOWN_SECONDS <= 600


# ---------------------------------------------------------------------------
# Through the tool
# ---------------------------------------------------------------------------


class CountingTool(WebSearchTool):
    """Counts real searches and returns a canned result."""

    def __init__(self, **kwargs):
        super().__init__(**kwargs)
        self.searches = 0
        self.failures = 0

    def _youcom_search(self, query, max_results):
        self.searches += 1
        if self.failures:
            self.failures -= 1
            raise RuntimeError("Entry Not Found")
        return ToolResult(
            tool_name="web_search",
            content="A real result.",
            success=True,
            metadata={"engine": "youcom"},
        )

    def _duckduckgo_result(self, query, max_results, *, fallback_from=None, reason=None):
        self.searches += 1
        metadata = {"engine": "duckduckgo"}
        if fallback_from:
            metadata["fallback_from"] = fallback_from
            metadata["degraded"] = True
        return ToolResult(
            tool_name="web_search",
            content="DuckDuckGo result.",
            success=True,
            metadata=metadata,
        )


def test_a_repeated_query_is_served_from_cache():
    tool = CountingTool(engine="youcom")

    first = tool.execute(query="who won the match")
    second = tool.execute(query="who won the match")

    assert tool.searches == 1, "the second query hit the network"
    assert first.content == second.content
    assert second.metadata.get("cached") is True
    assert "cached" not in (first.metadata or {})


def test_a_different_query_is_not_served_from_cache():
    tool = CountingTool(engine="youcom")

    tool.execute(query="first question")
    tool.execute(query="second question")

    assert tool.searches == 2


def test_a_failed_engine_is_not_retried_immediately():
    tool = CountingTool(engine="youcom")
    tool.failures = 1

    first = tool.execute(query="who won")
    assert first.metadata.get("degraded") is True

    before = tool.searches
    second = tool.execute(query="another question entirely")
    # The second call must go straight to the fallback, not re-pay the timeout.
    assert tool.searches == before + 1
    assert second.metadata.get("fallback_from") == "youcom"


def test_an_engine_recovers_after_a_success():
    tool = CountingTool(engine="youcom")
    tool.failures = 1

    tool.execute(query="failing question")
    tool._cooldown.record_success("youcom")

    tool.execute(query="fresh question")
    assert tool._cooldown.is_cooling("youcom") is False


def test_an_engine_that_RETURNS_a_failure_also_arms_the_cooldown():
    """Keyless You.com *returns* a 31-char error instead of raising.

    If only exceptions armed the cooldown, every call would re-pay the full
    timeout -- which is exactly the 5.7-6.8 s stall measured on this host.
    """

    class ReturningFailure(WebSearchTool):
        def __init__(self):
            super().__init__(engine="youcom")
            self.attempts = 0

        def _youcom_search(self, query, max_results):
            self.attempts += 1
            return ToolResult(
                tool_name="web_search", content="Entry Not Found", success=False
            )

        def _duckduckgo_result(self, query, max_results, *, fallback_from=None, reason=None):
            return ToolResult(
                tool_name="web_search",
                content="fallback",
                success=True,
                metadata={"engine": "duckduckgo", "degraded": True},
            )

    tool = ReturningFailure()

    tool.execute(query="one")
    tool.execute(query="two")
    tool.execute(query="three")

    assert tool.attempts == 1, tool.attempts


def test_a_cache_hit_does_not_touch_the_engine():
    tool = CountingTool(engine="youcom")
    tool.execute(query="repeat me")
    searches = tool.searches

    for _ in range(5):
        tool.execute(query="repeat me")

    assert tool.searches == searches
