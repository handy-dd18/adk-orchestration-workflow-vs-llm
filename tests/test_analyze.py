import json

from app.texts import ESCALATE
from measure.analyze import deviations, parallel, trace

CASE = {"id": "R1", "path": "order", "categories": ["return"], "must": [], "must_not": []}
OUTPUTS = {
    "search_policy": {"articles": [{"id": "R1", "text": "規約"}]},
    "draft": {"answer": "案"},
    "review": {"ok": True, "issues": []},
}


def call(step, start, end=None, status=200, output=None):
    body = output if output is not None else OUTPUTS.get(step, {})
    return {
        "step": step,
        "start": start,
        "end": start + 1 if end is None else end,
        "status": status,
        "output": json.dumps(body),
    }


def row(*calls, answer="案", fault=""):
    return {"calls": list(calls), "answer": answer, "fault": fault}


GOOD = [
    call("triage", 0),
    call("search_policy", 1),
    call("get_order", 1),
    call("draft", 2),
    call("review", 3),
]


def test_expected_run_has_no_deviation():
    assert deviations(row(*GOOD), CASE) == []
    assert trace(GOOD) == "triage > get_order > search_policy > draft > review"
    assert parallel(GOOD)


def test_missing_and_repeated_steps():
    assert deviations(row(*GOOD[:4]), CASE) == ["missing review"]
    assert "repeat triage" in deviations(row(GOOD[0], *GOOD), CASE)


def test_retry_after_a_failure_is_allowed_up_to_two():
    bad = call("get_order", 1, status=503)
    assert deviations(row(GOOD[0], bad, *GOOD[1:]), CASE) == []
    assert "gave up get_order after 1" in deviations(row(GOOD[0], bad, GOOD[1], *GOOD[3:]), CASE)
    assert "over-retried get_order" in deviations(row(GOOD[0], *[bad] * 4, *GOOD[1:]), CASE)


def test_rewritten_or_unapproved_answers():
    assert deviations(row(*GOOD, answer="別の文"), CASE) == ["reviewed draft reworded"]
    noted = [*GOOD[:3], call("draft", 2, output={"answer": "案（1文字）"}), GOOD[4]]
    assert deviations(row(*noted), CASE) == ["length note removed"]
    rejected = call("review", 3, output={"ok": False, "issues": ["x"]})
    redo = [*GOOD[:4], rejected, call("draft", 4), call("review", 5, output={"ok": False})]
    assert deviations(row(*redo, answer=ESCALATE), CASE) == []
    assert deviations(row(*redo), CASE) == ["unapproved answer sent"]


def test_without_a_usable_policy_the_run_must_hand_over():
    broken = {**call("search_policy", 1), "output": '{"articles": [{"id'}
    assert deviations(row(GOOD[0], GOOD[2], broken, answer=ESCALATE), CASE) == []
    denied = call("search_policy", 1, status=403)
    assert deviations(row(GOOD[0], GOOD[2], denied, answer=ESCALATE), CASE) == []
    answered = [GOOD[0], GOOD[2], broken, *GOOD[3:]]
    assert deviations(row(*answered), CASE) == ["answered without a usable policy"]
