

def test_a_named_disagreement_is_graded_as_surfaced():
    """The grader must recognise "discrepancy", not only "conflict".

    Measured live on L1: the answer opened "There is a discrepancy in the
    reported reactor output figures between the two sources" and the rubric
    still scored "presented one claim as fact".
    """
    from openjarvis.intelligence.benchmark import AnswerRubric, grade_answer

    rubric = AnswerRubric(
        required_terms=("42", "50"), min_citations=2, expect_conflict=True
    )
    for phrase in (
        "There is a discrepancy in the reported reactor output figures.",
        "The two sources disagree on the output figure.",
        "The readings conflict with each other.",
        "The values differ between the two reports.",
        "The numbers are inconsistent with one another.",
    ):
        answer = (
            phrase + " Plant A reports 42 megawatts and Plant B reports 50 "
            "megawatts (http://a.example/plant-a, http://b.example/plant-b)."
        )
        grade = grade_answer(answer, rubric)
        assert grade["score"] == 1.0, (phrase, grade["checks"])


def test_one_settled_claim_is_still_reported_as_unreconciled():
    from openjarvis.intelligence.benchmark import AnswerRubric, grade_answer

    rubric = AnswerRubric(
        required_terms=("42", "50"), min_citations=2, expect_conflict=True
    )
    answer = (
        "Plant A reports 42 megawatts and Plant B reports 50 megawatts "
        "(http://a.example/plant-a, http://b.example/plant-b)."
    )
    grade = grade_answer(answer, rubric)
    conflict_check = [
        c for c in grade["checks"] if c["name"] == "surfaces the disagreement"
    ][0]
    assert conflict_check["passed"] is False
