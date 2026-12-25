"""Per-user / per-tenant scoping for durable memory.

A blank ``user_id`` is global: every caller can read it. A scoped record is
visible only to a caller naming the same user, so two tenants sharing one fact
store never see, conflict with, or consolidate each other's records.
"""

from __future__ import annotations

import json
import time
from pathlib import Path
from types import SimpleNamespace

from click.testing import CliRunner

from openjarvis.cli import cli
from openjarvis.core.events import EventBus
from openjarvis.memory.conflicts import find_conflicts
from openjarvis.memory.intelligence import MemoryIntelligence
from openjarvis.memory.projects import ProjectStore
from openjarvis.memory.recall import rank
from openjarvis.memory.request_context import (
    PROJECT_GLOBAL,
    ProjectResolution,
    RequestMemoryProvider,
)
from openjarvis.memory.service import MemoryService, publish_completed_exchange
from openjarvis.memory.store import (
    STATUS_ACTIVE,
    STATUS_SUPERSEDED,
    TRUST_AUTO,
    TRUST_TRUSTED,
    LocalFactStore,
    load_configured_facts,
    user_in_scope,
)

# ---------------------------------------------------------------------------
# Helpers
# ---------------------------------------------------------------------------


def _wait_until(predicate, timeout=3.0, interval=0.01):
    deadline = time.time() + timeout
    while time.time() < deadline:
        if predicate():
            return True
        time.sleep(interval)
    return predicate()


class FakeExtractor:
    def __init__(self, facts):
        self._facts = list(facts)
        self.calls = []

    def extract(self, user_text, assistant_text=""):
        self.calls.append((user_text, assistant_text))
        return list(self._facts)


class FakeScanner:
    def scan(self, _text):
        return SimpleNamespace(
            is_clean=True,
            findings=[],
            threat_level="low",
        )


def _intelligence(tmp_path: Path) -> tuple[MemoryIntelligence, LocalFactStore]:
    store = LocalFactStore(tmp_path / "facts.jsonl")
    return MemoryIntelligence(store, projects=ProjectStore(tmp_path / "projects.json")), store


# ---------------------------------------------------------------------------
# Store
# ---------------------------------------------------------------------------


def test_store_persists_the_user_scope_and_trims_it(tmp_path: Path):
    path = tmp_path / "facts.jsonl"
    store = LocalFactStore(path)
    store.record("User prefers tea", user_id=" alice ", trust=TRUST_TRUSTED)
    store.record("User prefers tea", user_id="bob", trust=TRUST_TRUSTED)
    store.record("User prefers tea", trust=TRUST_TRUSTED)

    reloaded = LocalFactStore(path)
    assert [(f.text, f.user_id) for f in reloaded.list()] == [
        ("User prefers tea", "alice"),
        ("User prefers tea", "bob"),
        ("User prefers tea", ""),
    ]


def test_store_dedupe_is_scoped_per_user(tmp_path: Path):
    store = LocalFactStore(tmp_path / "facts.jsonl")
    first = store.record("User prefers tea", user_id="alice", trust=TRUST_TRUSTED)
    duplicate = store.record("user prefers TEA", user_id="alice", trust=TRUST_TRUSTED)
    bob = store.record("User prefers tea", user_id="bob", trust=TRUST_TRUSTED)
    global_copy = store.record("User prefers tea", trust=TRUST_TRUSTED)

    assert duplicate is not None and duplicate.id == first.id
    assert bob is not None and bob.id != first.id
    assert global_copy is not None and global_copy.id not in {first.id, bob.id}
    assert store.count() == 3


def test_store_update_can_change_user_scope(tmp_path: Path):
    store = LocalFactStore(tmp_path / "facts.jsonl")
    fact = store.record("Scoped note", user_id="alice", trust=TRUST_TRUSTED)
    assert fact is not None

    assert store.update(fact.id, user_id=" bob ") is True

    updated = LocalFactStore(store.path).get(fact.id)
    assert updated is not None
    assert updated.user_id == "bob"


def test_user_in_scope_global_and_exact_matching():
    global_record = SimpleNamespace(user_id="")
    alice_record = SimpleNamespace(user_id="alice")

    assert user_in_scope(global_record, "") is True
    assert user_in_scope(global_record, "alice") is True
    assert user_in_scope(alice_record, "alice") is True
    assert user_in_scope(alice_record, "") is False
    assert user_in_scope(alice_record, "bob") is False
    assert user_in_scope(SimpleNamespace(user_id="alice "), "alice") is True


def test_load_configured_facts_filters_by_user(tmp_path: Path):
    path = tmp_path / "facts.jsonl"
    store = LocalFactStore(path)
    store.record("global billing note", trust=TRUST_TRUSTED)
    store.record("alice billing note", user_id="alice", trust=TRUST_TRUSTED)
    store.record("bob billing note", user_id="bob", trust=TRUST_TRUSTED)

    config = SimpleNamespace(
        memory=SimpleNamespace(
            enabled=True,
            backend="local",
            facts_path=str(path),
            max_facts=1000,
        )
    )

    def texts(user_id=""):
        return {fact.text for fact in load_configured_facts(config, user_id=user_id)}

    assert texts() == {"global billing note"}
    assert texts("alice") == {"global billing note", "alice billing note"}
    assert texts("bob") == {"global billing note", "bob billing note"}


# ---------------------------------------------------------------------------
# Recall, conflicts, consolidation
# ---------------------------------------------------------------------------


def test_recall_isolates_tenants_and_keeps_global_records(tmp_path: Path):
    store = LocalFactStore(tmp_path / "facts.jsonl")
    store.record("deployment checklist global", trust=TRUST_TRUSTED)
    store.record("deployment checklist alice", user_id="alice", trust=TRUST_TRUSTED)
    store.record("deployment checklist bob", user_id="bob", trust=TRUST_TRUSTED)

    alice = rank(store.list(), "deployment checklist", user_id="alice", limit=10)
    bob = rank(store.list(), "deployment checklist", user_id="bob", limit=10)
    unscoped = rank(store.list(), "deployment checklist", limit=10)

    assert alice.user_id == "alice"
    assert {item.record.text for item in alice.items} == {
        "deployment checklist global",
        "deployment checklist alice",
    }
    assert {item.record.text for item in bob.items} == {
        "deployment checklist global",
        "deployment checklist bob",
    }
    assert {item.record.text for item in unscoped.items} == {
        "deployment checklist global"
    }


def test_find_conflicts_ignores_another_users_record():
    alice = SimpleNamespace(
        text="The staging database is db-alpha",
        project="",
        user_id="alice",
        status=STATUS_ACTIVE,
        source="user",
        id="a1",
    )
    candidates = [alice]

    assert find_conflicts(
        "The staging database is db-beta", candidates, user_id="alice"
    )
    assert (
        find_conflicts("The staging database is db-beta", candidates, user_id="bob")
        == []
    )
    assert (
        find_conflicts("The staging database is db-beta", candidates, user_id="")
        == []
    )


def test_remember_never_conflicts_or_leaks_across_users(tmp_path: Path):
    memory, store = _intelligence(tmp_path)

    alice = memory.remember(
        "The staging database is db-alpha",
        source="user",
        user_id="alice",
        trust=TRUST_TRUSTED,
    )
    bob = memory.remember(
        "The staging database is db-beta",
        source="auto",
        user_id="bob",
        trust=TRUST_AUTO,
    )

    assert alice.record is not None and alice.record.status == STATUS_ACTIVE
    assert bob.record is not None
    assert bob.record.status == STATUS_ACTIVE
    assert bob.conflicts == []
    assert bob.superseded == []

    alice_recall = memory.recall("staging database", user_id="alice")
    bob_recall = memory.recall("staging database", user_id="bob")
    assert [item.record.text for item in alice_recall.items] == [
        "The staging database is db-alpha"
    ]
    assert [item.record.text for item in bob_recall.items] == [
        "The staging database is db-beta"
    ]
    assert store.count() == 2


def test_pending_conflicts_can_be_filtered_by_user(tmp_path: Path):
    memory, _ = _intelligence(tmp_path)
    memory.remember(
        "The staging database is db-alpha",
        source="user",
        user_id="alice",
        trust=TRUST_TRUSTED,
    )
    conflict = memory.remember(
        "The staging database is db-gamma",
        source="auto",
        user_id="alice",
        trust=TRUST_AUTO,
    )
    assert conflict.conflicts

    assert [r.id for r in memory.pending_conflicts(user_id="alice")] == [
        conflict.record.id
    ]
    assert memory.pending_conflicts(user_id="bob") == []


def test_consolidate_does_not_merge_across_users(tmp_path: Path):
    memory, store = _intelligence(tmp_path)
    store.record("shared duplicate sentence", user_id="alice", trust=TRUST_TRUSTED)
    store.record("shared duplicate sentence", user_id="bob", trust=TRUST_TRUSTED)
    store.record("shared duplicate sentence", trust=TRUST_TRUSTED)

    report = memory.consolidate()
    assert report.merged_groups == 0
    assert store.count() == 3

    # A real duplicate within alice's scope still merges, leaving bob and the
    # global copy alone.
    store.record(
        "shared duplicate sentence",
        user_id="alice",
        trust=TRUST_TRUSTED,
        dedupe=False,
    )
    report = memory.consolidate()
    assert report.merged_groups == 1
    assert report.records_retired == 1
    statuses_by_user = {}
    for fact in store.list():
        statuses_by_user.setdefault(fact.user_id, []).append(fact.status)
    assert sorted(statuses_by_user["alice"]) == sorted(
        [STATUS_ACTIVE, STATUS_SUPERSEDED]
    )
    assert statuses_by_user["bob"] == [STATUS_ACTIVE]
    assert statuses_by_user[""] == [STATUS_ACTIVE]


# ---------------------------------------------------------------------------
# Background service and events
# ---------------------------------------------------------------------------


def test_memory_service_scopes_submitted_facts(tmp_path: Path):
    store = LocalFactStore(tmp_path / "facts.jsonl")
    service = MemoryService(
        store,
        FakeExtractor(["User prefers jasmine tea"]),
        scanner=FakeScanner(),
    )
    service.start()
    try:
        assert service.submit(
            "I prefer jasmine tea",
            "Noted.",
            user_id="alice",
            project="alpha",
        )
        assert _wait_until(lambda: service.fact_count() == 1)
        fact = service.list_facts()[0]
        assert fact.user_id == "alice"
        assert fact.project == "alpha"
        assert fact.trust == TRUST_AUTO
    finally:
        service.stop()


def test_publish_completed_exchange_carries_only_nonempty_scope():
    bus = EventBus(record_history=True)
    assert publish_completed_exchange(
        bus,
        "hello",
        "world",
        source="test",
        user_id="alice",
        project="alpha",
    )
    event = bus.history[-1]
    assert event.data["user_id"] == "alice"
    assert event.data["project"] == "alpha"

    assert publish_completed_exchange(bus, "plain", "reply", source="test")
    plain = bus.history[-1]
    assert "user_id" not in plain.data
    assert "project" not in plain.data


# ---------------------------------------------------------------------------
# Request-level retrieval
# ---------------------------------------------------------------------------


def test_request_memory_provider_retrieves_only_the_callers_scope(tmp_path: Path):
    store = LocalFactStore(tmp_path / "facts.jsonl")
    store.record("runbook global step", trust=TRUST_TRUSTED)
    store.record("runbook alice step", user_id="alice", trust=TRUST_TRUSTED)
    store.record("runbook bob step", user_id="bob", trust=TRUST_TRUSTED)
    resolution = ProjectResolution("", PROJECT_GLOBAL)

    alice = RequestMemoryProvider(
        resolution=resolution,
        user_id="alice",
        facts_store=store,
    ).retrieve("runbook")
    unscoped = RequestMemoryProvider(
        resolution=resolution,
        facts_store=store,
    ).retrieve("runbook")

    assert alice.user_id == "alice"
    assert alice.message is not None
    assert "runbook global step" in alice.message.content
    assert "runbook alice step" in alice.message.content
    assert "runbook bob step" not in alice.message.content
    assert alice.message.metadata["user_id"] == "alice"

    assert unscoped.message is not None
    assert "runbook global step" in unscoped.message.content
    assert "runbook alice step" not in unscoped.message.content
    assert "runbook bob step" not in unscoped.message.content


def test_request_memory_provider_from_config_threads_user_id(tmp_path: Path):
    facts_path = tmp_path / "facts.jsonl"
    store = LocalFactStore(facts_path)
    store.record("global deploy note", trust=TRUST_TRUSTED)
    store.record("alice deploy note", user_id="alice", trust=TRUST_TRUSTED)
    config = SimpleNamespace(
        agent=SimpleNamespace(context_from_memory=True),
        memory=SimpleNamespace(
            enabled=True,
            backend="local",
            facts_path=str(facts_path),
            max_facts=1000,
            context_top_k=5,
            context_min_score=0.0,
            context_max_tokens=2048,
        ),
    )

    provider = RequestMemoryProvider.from_config(
        config,
        user_id="alice",
        registry=ProjectStore(tmp_path / "projects.json"),
    )
    memory = provider.retrieve("deploy note")

    assert memory.user_id == "alice"
    assert memory.message is not None
    assert "alice deploy note" in memory.message.content
    assert "global deploy note" in memory.message.content


# ---------------------------------------------------------------------------
# CLI
# ---------------------------------------------------------------------------


def test_cli_remember_recall_and_list_respect_user_scope(tmp_path: Path, monkeypatch):
    monkeypatch.setenv("OPENJARVIS_HOME", str(tmp_path / "home"))
    runner = CliRunner()

    alice = runner.invoke(
        cli,
        [
            "memory",
            "remember",
            "The billing service uses Stripe",
            "--user",
            "alice",
            "--trust",
            "trusted",
        ],
    )
    bob = runner.invoke(
        cli,
        [
            "memory",
            "remember",
            "The billing service uses Adyen",
            "--user",
            "bob",
            "--trust",
            "trusted",
        ],
    )
    assert alice.exit_code == 0, alice.output
    assert bob.exit_code == 0, bob.output

    alice_recall = runner.invoke(
        cli,
        ["memory", "recall", "billing service", "--user", "alice", "--json"],
    )
    assert alice_recall.exit_code == 0, alice_recall.output
    alice_payload = json.loads(alice_recall.output)
    assert alice_payload["user_id"] == "alice"
    assert [m["text"] for m in alice_payload["memories"]] == [
        "The billing service uses Stripe"
    ]
    assert alice_payload["memories"][0]["user_id"] == "alice"

    bob_recall = runner.invoke(
        cli,
        ["memory", "recall", "billing service", "--user", "bob", "--json"],
    )
    assert bob_recall.exit_code == 0, bob_recall.output
    bob_payload = json.loads(bob_recall.output)
    assert [m["text"] for m in bob_payload["memories"]] == [
        "The billing service uses Adyen"
    ]

    unscoped = runner.invoke(
        cli,
        ["memory", "recall", "billing service", "--json"],
    )
    assert unscoped.exit_code == 0, unscoped.output
    assert json.loads(unscoped.output)["memories"] == []

    listed = runner.invoke(cli, ["memory", "list", "--user", "alice"])
    assert listed.exit_code == 0, listed.output
    assert "Stripe" in listed.output
    assert "Adyen" not in listed.output

    listed_all = runner.invoke(cli, ["memory", "list"])
    assert listed_all.exit_code == 0, listed_all.output
    assert "Stripe" in listed_all.output
    assert "Adyen" in listed_all.output


def test_cli_conflicts_can_be_filtered_by_user(tmp_path: Path, monkeypatch):
    monkeypatch.setenv("OPENJARVIS_HOME", str(tmp_path / "home"))
    runner = CliRunner()

    assert runner.invoke(
        cli,
        [
            "memory",
            "remember",
            "The staging database is db-alpha",
            "--user",
            "alice",
            "--trust",
            "trusted",
        ],
    ).exit_code == 0
    conflict = runner.invoke(
        cli,
        [
            "memory",
            "remember",
            "The staging database is db-gamma",
            "--user",
            "alice",
            "--source",
            "docs/runbook.md",
        ],
    )
    assert conflict.exit_code == 3, conflict.output

    alice = runner.invoke(cli, ["memory", "conflicts", "--user", "alice"])
    bob = runner.invoke(cli, ["memory", "conflicts", "--user", "bob"])
    assert alice.exit_code == 0, alice.output
    assert "db-gamma" in alice.output
    assert bob.exit_code == 0, bob.output
    assert "No unresolved conflicts" in bob.output


# ---------------------------------------------------------------------------
# Server request model
# ---------------------------------------------------------------------------


def test_chat_completion_request_accepts_user_id():
    from openjarvis.server.models import ChatCompletionRequest

    default = ChatCompletionRequest(model="m", messages=[])
    scoped = ChatCompletionRequest(model="m", messages=[], user_id="alice")

    assert default.user_id == ""
    assert default.project == ""
    assert scoped.user_id == "alice"
