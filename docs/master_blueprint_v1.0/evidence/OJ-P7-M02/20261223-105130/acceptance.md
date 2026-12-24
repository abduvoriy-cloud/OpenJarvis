# OJ-P7-M02 — Acceptance (Tool receipt, verification & synthesis consistency hardening)

**Sana:** 2026-12-23 · **Evidence:** `docs/master_blueprint_v1.0/evidence/OJ-P7-M02/20261223-105130/`

**Scope:** isolated fixture testlar va simulated probe. Real Ollama call, real user data, live desktop, production config yoki runtime policy o'zgartirilmadi.

| # | Acceptance criterion | Natija | Dalil |
|---:|---|---|---|
| 1 | Verification da'vosi (`verified`/`independently verified`) faqat kamida bitta receipt-backed verified tool bo'lsa ruxsat etiladi | PASS | `test_verification_claim_rule_requires_at_least_one_verified_tool`, `test_a_verified_claim_without_any_verified_receipt_is_unsupported`, `test_a_verified_claim_is_consistent_when_a_receipt_backed_call_exists`, `test_negated_and_machine_notice_verification_words_are_not_claims`, `test_empty_answer_makes_no_claim` |
| 2 | Forged verified receipt numeric evidence sifatida qabul qilinmaydi; synthesis check verified values bo'lmasa "checked" bo'lmaydi | PASS | `test_a_forged_verified_result_is_not_numeric_evidence`, `test_numeric_synthesis_check_is_not_checked_without_verified_values` |
| 3 | Coordinator unverified/forged da'voda model matnini saqlaydi va bitta machine-generated caveat qo'shadi; real verified receipt bo'lsa caveat qo'shilmaydi | PASS | `test_coordinator_denies_a_verified_claim_when_tools_are_unverified`, `test_coordinator_denies_a_verified_claim_for_a_forged_receipt`, `test_coordinator_keeps_a_verified_claim_when_a_real_receipt_exists`; probe `unverified_run.caveat_appended=true`, `forged_run.caveat_appended=true`, `verified_run.no_caveat=true` |
| 4 | Umumiy summary'da `verification_claims` bloki va limitation ko'rinadi | PASS | `test_unsupported_verification_claim_surfaces_in_the_shared_summary`; probe `summary_limitations` ichida "the answer claims verification but no tool call was independently verified" |
| 5 | Javobda keltirilgan, run hech qachon ko'rmagan URL `unknown_citations`/`cited_unretrieved` sifatida belgilanadi; aloqasiz manba bilan "supported" qilinmaydi | PASS | `test_research_flags_a_cited_url_the_run_never_saw`, `test_research_known_retrieved_citation_is_not_unknown`, `test_research_mention_caveat_still_wins_for_search_only_citations`, `test_an_unknown_cited_url_is_not_supported_by_an_unrelated_source`, `test_coordinator_flags_an_invented_source_in_the_answer` |
| 6 | Trace'da bounded `evidence` bloki saqlanadi (tool evidence, synthesis, research, verification claims); unverified run "verified" ga ko'tarilmaydi; orchestration metadata bo'lmasa blok yo'q | PASS | `test_trace_records_a_bounded_evidence_block`, `test_trace_evidence_never_upgrades_an_unverified_run`, `test_trace_without_orchestration_metadata_has_no_evidence_block`; probe `trace_evidence.unverified.tool_evidence=unverified`, `trace_evidence.verified.tool_evidence=verified`, persisted metadata evidence bilan teng |
| 7 | Yangi receipt/consistency testlari fail-before -> pass; calculator va noto'g'ri receipt testlari 0 failed | PASS | `pytest_before.txt` 16 failed / 3 passed -> `pytest_targeted.txt` 19 passed (9.00 s) |
| 8 | Regression 0 failed | PASS | `pytest_regression.txt` 159 passed (16.90 s); `pytest_broad.txt` `tests/orchestration tests/traces` 618 passed (94.38 s) |
| 9 | Ruff/compile toza; config va hardware/model routing invariantlari o'zgarmagan | PASS | `ruff.txt` All checks passed; `py_compile.txt` rc 0; config SHA-256 `ebb762735100fa0f33d59e4b3e4ad0c7ab42100654efd24196adb8ffbc847748` (1352 bytes) o'zgarmagan; git porcelain 708 (339 modified, 369 untracked, 0 staged) |

**Fail-before:** `pytest_before.txt` — 16 failed, 3 passed (verification-claim rule, coordinator caveat, research unknown citations, relevance unknown URL, summary, trace evidence bloki yo'q edi).

**Simulated belgisi:** probe `probe_receipt_consistency.py` fixture agent/engine va temp trace store'dan foydalanadi, `"simulated": true` mavjud. Verified receipt real `_issue_verification_receipt` helper'i bilan yaratilgan, lekin tool execution o'zi fixture. Live Ollama/calculator chaqiruvi bu mission'da bajarilmadi.

**Qaror:** PASS (isolated fixture scope).
