"""Context models, provenance mapping, legacy compatibility and store fields."""

from __future__ import annotations

import json
import time

from openjarvis.context import (
    AUTHORITATIVE_PROVENANCE,
    CATEGORY_DECISION,
    CATEGORY_GOAL,
    CATEGORY_KNOWLEDGE,
    CATEGORY_PREFERENCE,
    CONTEXT_CATEGORIES,
    PROVENANCE_LABELS,
    PROV_DERIVED,
    PROV_IMPORTED,
    PROV_UNVERIFIED_INFERENCE,
    PROV_USER_APPROVED,
    PROV_USER_PROVIDED,
    PROV_VERIFIED_SYSTEM,
    ContextRecord,
    due_timestamp,
    is_authoritative,
    normalize_category,
    normalize_provenance,
    normalize_text_key,
    provenance_for_write,
    provenance_of,
    record_category,
    stable_id,
    stale_info,
    token_estimate,
)
from openjarvis.memory.store import (
    STATUS_ACTIVE,
    STATUS_CONFLICTED,
    STATUS_SUPERSEDED,
    TRUST_AUTO,
    TRUST_TRUSTED,
    TRUST_UNTRUSTED,
    Fact,
    LocalFactStore,
)


class TestCategoriesAndProvenanceVocabulary:
    def test_required_categories_exist(self) -> None:
        for required in (
            "goal",
            "project",
            "preference",
            "decision",
            "ongoing_work",
            "knowledge",
            "constraint",
            "milestone",
            "blocker",
        ):
            assert required in CONTEXT_CATEGORIES

    def test_category_aliases_normalise(self) -> None:
        assert normalize_category("goals") == CATEGORY_GOAL
        assert normalize_category("Ongoing Work") == "ongoing_work"
        assert normalize_category("decisions") == CATEGORY_DECISION
        assert normalize_category("fact") == CATEGORY_KNOWLEDGE
        assert normalize_category("nonsense") == ""
        assert normalize_category(None) == ""

    def test_six_provenance_labels_and_only_three_authoritative(self) -> None:
        assert set(PROVENANCE_LABELS) == {
            PROV_USER_PROVIDED,
            PROV_USER_APPROVED,
            PROV_VERIFIED_SYSTEM,
            PROV_IMPORTED,
            PROV_DERIVED,
            PROV_UNVERIFIED_INFERENCE,
        }
        assert AUTHORITATIVE_PROVENANCE == {
            PROV_USER_PROVIDED,
            PROV_USER_APPROVED,
            PROV_VERIFIED_SYSTEM,
        }

    def test_provenance_aliases(self) -> None:
        assert normalize_provenance("user-provided") == PROV_USER_PROVIDED
        assert normalize_provenance("approved") == PROV_USER_APPROVED
        assert normalize_provenance("verified") == PROV_VERIFIED_SYSTEM
        assert normalize_provenance("inferred") == PROV_UNVERIFIED_INFERENCE
        assert normalize_provenance("made-up") == ""

    def test_source_and_trust_channel_mapping(self) -> None:
        mapping = {
            PROV_USER_PROVIDED: ("user", TRUST_TRUSTED),
            PROV_USER_APPROVED: ("user-approved", TRUST_TRUSTED),
            PROV_VERIFIED_SYSTEM: ("system:verified", TRUST_TRUSTED),
            PROV_IMPORTED: ("doc:import", TRUST_AUTO),
            PROV_DERIVED: ("auto:derived", TRUST_AUTO),
            PROV_UNVERIFIED_INFERENCE: ("auto:inferred", TRUST_UNTRUSTED),
        }
        for label, (source, trust) in mapping.items():
            result = provenance_for_write(label)
            assert result["provenance"] == label
            assert result["source"] == source
            assert result["trust"] == trust

    def test_unknown_provenance_does_not_default_to_user(self) -> None:
        result = provenance_for_write("mystery", source="doc:x", trust=TRUST_AUTO)
        assert result["provenance"] == ""
        assert result["source"] == "doc:x"
        assert result["trust"] == TRUST_AUTO


class TestLegacyRecordCompatibility:
    def test_legacy_fact_without_category_or_meta_parses(self) -> None:
        fact = Fact(text="User prefers dark mode", source="user", trust=TRUST_TRUSTED)
        assert fact.category == ""
        assert fact.meta == {}
        assert provenance_of(fact) == PROV_USER_PROVIDED
        assert is_authoritative(fact) is True
        assert record_category(fact) == ""

    def test_legacy_trust_and_source_mapping_is_conservative(self) -> None:
        assert provenance_of(Fact(text="x", source="user", trust=TRUST_UNTRUSTED)) == (
            PROV_UNVERIFIED_INFERENCE
        )
        assert provenance_of(Fact(text="x", source="user", trust="")) == (
            PROV_UNVERIFIED_INFERENCE
        )
        assert provenance_of(Fact(text="x", source="doc:notes", trust=TRUST_AUTO)) == (
            PROV_IMPORTED
        )
        assert provenance_of(Fact(text="x", source="auto:turn", trust=TRUST_AUTO)) == (
            PROV_DERIVED
        )
        assert provenance_of(Fact(text="x", source="system:x", trust=TRUST_TRUSTED)) == (
            PROV_VERIFIED_SYSTEM
        )

    def test_explicit_meta_provenance_wins(self) -> None:
        fact = Fact(
            text="x",
            source="user",
            trust=TRUST_TRUSTED,
            meta={"provenance": PROV_IMPORTED},
        )
        assert provenance_of(fact) == PROV_IMPORTED
        assert is_authoritative(fact) is False

    def test_conflicted_or_superseded_record_is_never_authoritative(self) -> None:
        base = dict(
            id="r1",
            text="x",
            source="user",
            trust=TRUST_TRUSTED,
            category=CATEGORY_GOAL,
            meta={"provenance": PROV_USER_PROVIDED},
        )
        assert is_authoritative(Fact(**base, status=STATUS_ACTIVE)) is True
        assert is_authoritative(Fact(**base, status=STATUS_CONFLICTED)) is False
        assert is_authoritative(Fact(**base, status=STATUS_SUPERSEDED)) is False

    def test_category_falls_back_to_meta(self) -> None:
        fact = Fact(text="x", meta={"category": "decisions"})
        assert record_category(fact) == CATEGORY_DECISION


class TestTimeAndTextHelpers:
    def test_explicit_due_timestamp_only(self) -> None:
        assert due_timestamp(Fact(text="due tomorrow")) == 0.0
        assert due_timestamp(Fact(text="x", meta={"due_at": 1234})) == 1234.0
        assert due_timestamp(Fact(text="x", meta={"deadline_at": "1970-01-01T00:20:00Z"})) == (
            1200.0
        )
        assert due_timestamp(Fact(text="x", meta={"due_at": "not a date"})) == 0.0

    def test_staleness_uses_category_threshold_and_never_marks_unknown_age(self) -> None:
        now = 1_800_000_000.0
        fresh = Fact(text="x", created_at=now - 5 * 86400, category="ongoing_work")
        old = Fact(text="x", created_at=now - 20 * 86400, category="ongoing_work")
        unknown = Fact(text="x", created_at=0.0, category="ongoing_work")
        superseded = Fact(
            text="x",
            created_at=now - 500 * 86400,
            category="ongoing_work",
            status=STATUS_SUPERSEDED,
        )
        assert stale_info(fresh, now=now)[0] is False
        is_stale, reason = stale_info(old, now=now)
        assert is_stale is True and "14 days" in reason
        assert stale_info(unknown, now=now) == (False, "")
        assert stale_info(superseded, now=now) == (False, "")
        explicit = Fact(text="x", created_at=now, meta={"stale": True, "stale_reason": "manual"})
        assert stale_info(explicit, now=now) == (True, "manual")

    def test_normalization_helpers_are_deterministic(self) -> None:
        assert normalize_text_key("  Hello,   World! ") == "hello, world"
        assert stable_id("ctxrec", "a", "b") == stable_id("ctxrec", "a", "b")
        assert stable_id("ctxrec", "a", "b") != stable_id("ctxrec", "a", "c")
        assert token_estimate("one two three") == 3
        assert token_estimate("") == 0


class TestStoreRoundTrip:
    def test_category_and_meta_persist_in_fact_store(self, tmp_path) -> None:
        path = tmp_path / "facts.jsonl"
        store = LocalFactStore(path)
        from openjarvis.memory.intelligence import MemoryIntelligence

        intelligence = MemoryIntelligence(store)
        outcome = intelligence.remember(
            "Use sqlite for staging",
            source="user",
            trust=TRUST_TRUSTED,
            category=CATEGORY_DECISION,
            meta={"provenance": PROV_USER_PROVIDED, "rationale": "cheap"},
        )
        record_id = outcome.record.id
        assert outcome.record.category == CATEGORY_DECISION
        assert outcome.record.meta["rationale"] == "cheap"
        # Reload from disk with a brand-new store instance.
        reloaded = LocalFactStore(path).get(record_id)
        assert reloaded is not None
        assert reloaded.category == CATEGORY_DECISION
        assert reloaded.meta["provenance"] == PROV_USER_PROVIDED
        raw = json.loads(path.read_text(encoding="utf-8").splitlines()[0])
        assert raw["category"] == CATEGORY_DECISION
        assert raw["meta"]["rationale"] == "cheap"

    def test_legacy_jsonl_without_new_fields_loads(self, tmp_path) -> None:
        path = tmp_path / "facts.jsonl"
        path.write_text(
            json.dumps(
                {
                    "text": "Legacy preference: dark mode",
                    "source": "user",
                    "trust": TRUST_TRUSTED,
                    "id": "legacy1",
                    "created_at": time.time(),
                }
            )
            + "\n",
            encoding="utf-8",
        )
        fact = LocalFactStore(path).get("legacy1")
        assert fact is not None
        assert fact.category == ""
        assert fact.meta == {}
        view = ContextRecord.from_fact(fact)
        assert view.provenance == PROV_USER_PROVIDED
        assert view.authoritative is True

    def test_protected_category_conflicts_instead_of_silent_supersession(
        self, tmp_path
    ) -> None:
        from openjarvis.memory.intelligence import MemoryIntelligence

        store = LocalFactStore(tmp_path / "facts.jsonl")
        intelligence = MemoryIntelligence(store)
        first = intelligence.remember(
            "The staging database is postgres",
            source="user",
            trust=TRUST_TRUSTED,
            category=CATEGORY_DECISION,
            meta={"provenance": PROV_USER_PROVIDED},
            protect_existing=True,
        )
        second = intelligence.remember(
            "The staging database is sqlite",
            source="user",
            trust=TRUST_TRUSTED,
            category=CATEGORY_DECISION,
            meta={"provenance": PROV_USER_PROVIDED},
            protect_existing=True,
        )
        assert first.record is not None
        assert second.conflicts, "protected decision change must be a conflict"
        assert not second.superseded
        old = store.get(first.record.id)
        assert old is not None and old.status == STATUS_ACTIVE
        assert second.record is not None and second.record.status == STATUS_CONFLICTED

    def test_default_remember_keeps_legacy_supersession(self, tmp_path) -> None:
        from openjarvis.memory.intelligence import MemoryIntelligence

        store = LocalFactStore(tmp_path / "facts.jsonl")
        intelligence = MemoryIntelligence(store)
        first = intelligence.remember(
            "favourite editor is vim", source="user", trust=TRUST_TRUSTED
        )
        second = intelligence.remember(
            "favourite editor is emacs", source="user", trust=TRUST_TRUSTED
        )
        assert second.superseded or not second.conflicts
        assert store.get(first.record.id).status == STATUS_SUPERSEDED
        assert second.record.status == STATUS_ACTIVE
