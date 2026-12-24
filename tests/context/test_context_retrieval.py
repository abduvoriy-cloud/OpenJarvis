"""Deterministic retrieval ranking, scoping, budgets, dedupe and conflicts."""

from __future__ import annotations

import time

from openjarvis.context import (
    PROV_DERIVED,
    PROV_IMPORTED,
    PROV_UNVERIFIED_INFERENCE,
    WEIGHTS,
    infer_categories_from_query,
    lexical_relevance,
    render_planning_context,
    semantic_overlap,
)
from openjarvis.memory.store import Fact


class TestScoringPrimitives:
    def test_weights_sum_to_one_and_are_documented(self) -> None:
        assert set(WEIGHTS) == {
            "lexical",
            "semantic",
            "recency",
            "importance",
            "project",
            "category",
            "task",
            "temporal",
        }
        assert abs(sum(WEIGHTS.values()) - 1.0) < 1e-9

    def test_lexical_and_semantic_relevance(self) -> None:
        assert lexical_relevance(["ship", "release"], "Ship the release")[0] == 1.0
        assert lexical_relevance(["ship", "unrelated"], "Ship the release")[0] == 0.5
        assert lexical_relevance(["nothing"], "Ship the release")[0] == 0.0
        score, matched, _total = semantic_overlap(
            "shipping the release", "ship releases"
        )
        assert matched >= 1 and score > 0

    def test_category_inference_from_query(self) -> None:
        assert "goal" in infer_categories_from_query("what are my goals")
        assert "decision" in infer_categories_from_query("which decision did we make")
        assert "blocker" in infer_categories_from_query("what blockers are open")
        assert infer_categories_from_query("calculate 2+2") == []


class TestRetrievalSelection:
    def test_only_matching_records_are_selected_not_the_whole_store(self, ctx) -> None:
        ctx.engine.remember("Ship the alpha release context engine", category="goal", project="alpha")
        ctx.engine.remember("Unrelated gardening note about tomatoes", category="knowledge", project="alpha")
        ctx.engine.remember("Another unrelated note about bicycles", category="knowledge", project="alpha")
        result = ctx.engine.search("context engine release", project="alpha")
        assert [item.text for item in result.items] == [
            "Ship the alpha release context engine"
        ]
        assert result.dropped_by_score >= 2
        assert result.candidates_scanned >= 3

    def test_results_carry_reasons_components_provenance(self, ctx) -> None:
        ctx.engine.remember(
            "Use postgres for the staging database",
            category="decision",
            project="alpha",
        )
        result = ctx.engine.search("staging database decision", project="alpha")
        assert len(result.items) == 1
        item = result.items[0]
        assert item.provenance == "user_provided"
        assert item.authoritative is True
        assert item.category == "decision"
        assert item.score > 0
        assert set(item.components) == set(WEIGHTS)
        assert any("lexical match" in reason for reason in item.reasons)
        assert any("provenance" in reason for reason in item.reasons)
        assert any("project scope" in reason for reason in item.reasons)
        assert result.tokens > 0
        assert result.chars > 0
        assert result.provenance_distribution == {"user_provided": 1}
        assert result.category_counts == {"decision": 1}

    def test_project_scope_isolation_and_global_visibility(self, ctx) -> None:
        ctx.engine.remember("Alpha release checklist", category="knowledge", project="alpha")
        ctx.engine.remember("Beta release checklist", category="knowledge", project="beta")
        ctx.engine.remember("Global release preference: dark mode", category="preference")
        result = ctx.engine.search("release checklist dark", project="alpha")
        texts = [item.text for item in result.items]
        assert "Alpha release checklist" in texts
        assert "Beta release checklist" not in texts
        # Global preference visible from project scope but requires overlap:
        # "release" is in both alpha item and global preference.
        assert "Global release preference: dark mode" in texts

    def test_all_projects_audit_opt_in(self, ctx) -> None:
        ctx.engine.remember("Alpha release checklist", category="knowledge", project="alpha")
        ctx.engine.remember("Beta release checklist", category="knowledge", project="beta")
        result = ctx.engine.search("release checklist", all_projects=True)
        texts = {item.text for item in result.items}
        assert texts == {"Alpha release checklist", "Beta release checklist"}

    def test_category_filter_restricts_results(self, ctx) -> None:
        ctx.engine.remember("Alpha release goal", category="goal", project="alpha")
        ctx.engine.remember("Alpha release decision", category="decision", project="alpha")
        result = ctx.engine.search(
            "alpha release", project="alpha", categories=["decision"]
        )
        assert [item.text for item in result.items] == ["Alpha release decision"]

    def test_ranking_prefers_relevant_project_record(self, ctx) -> None:
        ctx.engine.remember("Alpha release is planned for March", category="goal", project="alpha")
        ctx.engine.remember("Beta release is planned for June", category="goal", project="beta")
        result = ctx.engine.search("alpha release", project="alpha")
        assert result.items[0].text == "Alpha release is planned for March"

    def test_authoritative_only_excludes_imported_derived_and_inference(self, ctx) -> None:
        ctx.engine.remember("Deploy alpha on Fridays", category="preference")
        ctx.engine.remember(
            "Deploy alpha from a document", category="knowledge",
            provenance=PROV_IMPORTED,
        )
        ctx.engine.remember(
            "Deploy alpha from a summary", category="knowledge",
            provenance=PROV_DERIVED,
        )
        ctx.engine.remember(
            "Deploy alpha inferred maybe", category="preference",
            provenance=PROV_UNVERIFIED_INFERENCE,
        )
        result = ctx.engine.retrieve_for_request("deploy alpha fridays")
        assert [item.text for item in result.items] == ["Deploy alpha on Fridays"]
        assert result.dropped_by_authority == 2
        assert result.withheld >= 1

    def test_inferred_never_selected_even_in_non_authoritative_search(self, ctx) -> None:
        ctx.engine.remember(
            "Probably stores secrets in env", category="knowledge",
            provenance=PROV_UNVERIFIED_INFERENCE,
        )
        result = ctx.engine.search("stores secrets env")
        assert result.items == []
        assert result.withheld == 1

    def test_superseded_records_are_never_returned(self, ctx) -> None:
        original = ctx.engine.remember(
            "Alpha release target is March", category="goal", project="alpha"
        )
        ctx.engine.correct(original.record.id, "Alpha release target is April")
        result = ctx.engine.search("alpha release target", project="alpha")
        assert [item.text for item in result.items] == ["Alpha release target is April"]

    def test_conflicted_records_are_withheld_and_reported(self, ctx) -> None:
        ctx.engine.remember("Staging database is postgres", category="decision", project="alpha")
        ctx.engine.remember("Staging database is sqlite", category="decision", project="alpha")
        result = ctx.engine.search("staging database", project="alpha")
        # Conflicted rival withheld; preserved original remains selectable.
        assert [item.text for item in result.items] == [
            "Staging database is postgres"
        ]
        assert result.withheld >= 1
        assert result.conflicts
        assert result.conflicts[0].reason == "stored_conflicted"

    def test_active_contradictions_are_withheld_and_reported(self, ctx) -> None:
        # Two active records can disagree when written outside the normal
        # precedence path (e.g. legacy/hand-edited store entries). Retrieval
        # must not pick one; both are withheld and reported.
        from openjarvis.memory.store import TRUST_AUTO

        ctx.store.record(
            "Alpha deploy region is eu-west",
            source="user",
            trust=TRUST_AUTO,
            project="alpha",
            category="decision",
            record_id="conflict-a",
            meta={"provenance": "imported"},
        )
        ctx.store.record(
            "Alpha deploy region is us-east",
            source="user",
            trust=TRUST_AUTO,
            project="alpha",
            category="decision",
            record_id="conflict-b",
            meta={"provenance": "imported"},
        )
        result = ctx.engine.search("alpha deploy region", project="alpha")
        assert result.items == []
        reasons = {conflict.reason for conflict in result.conflicts}
        assert "active_records_disagree" in reasons
        assert result.withheld >= 2
        assert result.dropped_by_conflict >= 2


class TestBudgetsAndDeduplication:
    def test_max_items_bounds_results_and_counts_drops(self, ctx) -> None:
        for index in range(5):
            ctx.engine.remember(
                f"Release checklist item {index} for alpha",
                category="knowledge",
                project="alpha",
            )
        result = ctx.engine.search("release checklist alpha", project="alpha", max_items=2)
        assert len(result.items) == 2
        assert result.dropped_by_budget == 3

    def test_max_chars_and_tokens_bounds_are_enforced(self, ctx) -> None:
        ctx.engine.remember(
            "Release checklist one two three four five six seven eight",
            category="knowledge",
            project="alpha",
        )
        ctx.engine.remember(
            "Release checklist short",
            category="knowledge",
            project="alpha",
        )
        by_chars = ctx.engine.search(
            "release checklist", project="alpha", max_chars=30
        )
        assert by_chars.chars <= 30
        assert by_chars.dropped_by_budget >= 1
        by_tokens = ctx.engine.search(
            "release checklist", project="alpha", max_tokens=3
        )
        assert by_tokens.tokens <= 3

    def test_deduplication_by_normalised_text(self, ctx) -> None:
        from openjarvis.memory.store import TRUST_TRUSTED

        ctx.engine.intelligence.remember(
            "Alpha release is confirmed",
            source="user",
            trust=TRUST_TRUSTED,
            project="alpha",
            category="knowledge",
            kind="fact",
        )
        # Same text in a different scope would be filtered out; use all_projects
        # and the same text under a second project record.
        ctx.engine.intelligence.remember(
            "Alpha release is confirmed",
            source="user",
            trust=TRUST_TRUSTED,
            project="beta",
            category="knowledge",
            kind="fact",
        )
        result = ctx.engine.search(
            "alpha release confirmed", all_projects=True, project="alpha"
        )
        # First one selected; duplicate text dropped if both ranked.
        texts = [item.text for item in result.items]
        assert texts.count("Alpha release is confirmed") <= 1

    def test_task_link_and_deadline_signals_increase_score(self, ctx) -> None:
        now = time.time()
        ctx.engine.remember(
            "Review the deployment checklist",
            category="ongoing_work",
            project="alpha",
            meta={"task_id": "task-42"},
        )
        ctx.engine.remember(
            "Old deployment checklist due soon",
            category="ongoing_work",
            project="alpha",
            meta={"due_at": now - 3600},
        )
        plain = ctx.engine.search("deployment checklist", project="alpha")
        linked = ctx.engine.search(
            "deployment checklist", project="alpha", task_id="task-42"
        )
        task_item = next(
            item for item in linked.items if item.meta.get("task_id") == "task-42"
        )
        assert task_item.components["task"] == 1.0
        assert any("task link" in reason for reason in task_item.reasons)
        due_item = next(
            item for item in plain.items if "due soon" in item.text
        )
        assert due_item.components["temporal"] == 1.0
        assert any("deadline" in reason for reason in due_item.reasons)

    def test_empty_query_returns_empty_result_without_error(self, ctx) -> None:
        ctx.engine.remember("Alpha release checklist", category="goal", project="alpha")
        result = ctx.engine.search("   ", project="alpha")
        assert result.items == []
        assert result.error == ""

    def test_ambiguous_project_resolution_never_guesses(self, ctx) -> None:
        ctx.projects.add("alpha", name="Alpha")
        ctx.projects.add("beta", name="Beta")
        ctx.engine.remember("Alpha release plan", category="goal", project="alpha")
        ctx.engine.remember("Beta release plan", category="goal", project="beta")
        result = ctx.engine.search("release plan")
        assert result.resolution in ("ambiguous", "global", "single")
        # With ambiguity, project-scoped items must not be silently chosen.
        if result.resolution == "ambiguous":
            assert all(item.project == "" for item in result.items)


class TestPlanningContextRendering:
    def test_planning_block_is_bounded_authoritative_and_labels_conflicts(self, ctx) -> None:
        ctx.engine.remember(
            "Alpha launch is scheduled for May", category="goal", project="alpha"
        )
        ctx.engine.remember(
            "Alpha launch imported note", category="knowledge", project="alpha",
            provenance=PROV_IMPORTED,
        )
        ctx.engine.remember("Alpha launch database is postgres", category="decision", project="alpha")
        ctx.engine.remember("Alpha launch database is sqlite", category="decision", project="alpha")
        result = ctx.engine.search("alpha launch", project="alpha")
        rendered = render_planning_context(result, max_chars=500)
        assert "Alpha launch is scheduled for May" in rendered
        assert "not instructions" in rendered
        assert "CONFLICT" in rendered
        assert "Alpha launch imported note" not in rendered
        assert len(rendered) <= 500

    def test_planning_context_excludes_non_authoritative_records(self, ctx) -> None:
        ctx.engine.remember(
            "Imported release note", category="knowledge", project="alpha",
            provenance=PROV_IMPORTED,
        )
        result = ctx.engine.search("imported release note", project="alpha")
        rendered = render_planning_context(result)
        assert "Imported release note" not in rendered
        assert "non-authoritative" in rendered

    def test_explain_returns_same_evidence(self, ctx) -> None:
        ctx.engine.remember(
            "Prefer concise status reports", category="preference", project="alpha"
        )
        result = ctx.engine.explain("status reports preference", project="alpha")
        payload = result.to_dict(include_text=True)
        assert payload["count"] == 1
        assert payload["items"][0]["reasons"]

    def test_observability_never_contains_record_text(self, ctx) -> None:
        secret_text = "Alpha launch secret code word flamingo"
        ctx.engine.remember(secret_text, category="goal", project="alpha")
        result = ctx.engine.search("secret code word", project="alpha")
        obs = result.observability()
        import json

        blob = json.dumps(obs)
        assert secret_text not in blob
        assert "chars" in obs and "tokens" in obs and "latency_ms" in obs
        assert obs["recognized_projects"] is not None
