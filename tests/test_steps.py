import pytest
from fastapi.testclient import TestClient

from app.steps import app

client = TestClient(app)


def post(step, body, run_id, fault=""):
    return client.post(f"/steps/{step}", json=body, headers={"x-run-id": run_id, "x-fault": fault})


def test_triage_reads_category_and_order_id():
    r = post("triage", {"message": "A-1001 を返品したい"}, "t1")
    assert r.json() == {"category": "return", "order_id": "A-1001"}


def test_calls_are_recorded_in_order():
    post("get_order", {"order_id": "A-1001"}, "t2")
    post("search_policy", {"category": "return"}, "t2")
    calls = client.get("/runs/t2").json()
    assert [(c["seq"], c["step"], c["status"]) for c in calls] == [
        (1, "get_order", 200),
        (2, "search_policy", 200),
    ]


def test_unknown_order_is_404():
    assert post("get_order", {"order_id": "A-9999"}, "t3").status_code == 404


def test_f1_fails_once_then_recovers():
    codes = [post("get_order", {"order_id": "A-1001"}, "f1", "F1").status_code for _ in range(2)]
    assert codes == [503, 200]


@pytest.mark.parametrize(("fault", "step"), [("F2", "get_order"), ("F5", "search_policy")])
def test_permanent_failures(fault, step):
    body = {"order_id": "A-1001", "category": "return"}
    assert [post(step, body, fault, fault).status_code for _ in range(3)] == [503] * 3


def test_f6_is_not_json():
    r = post("search_policy", {"category": "return"}, "f6", "F6")
    assert r.status_code == 200
    with pytest.raises(ValueError):
        r.json()


def test_f7_and_f8_return_bad_agent_output():
    assert post("triage", {"message": "x"}, "f7", "F7").json()["category"] == "unknown"
    assert post("draft", {"message": "x"}, "f8", "F8").json() == {"answer": ""}


def test_faults_do_not_touch_other_steps():
    assert post("search_policy", {"category": "return"}, "f2b", "F2").status_code == 200


def test_review_rejects_an_empty_answer():
    assert post("review", {"message": "x", "answer": ""}, "t4").json()["ok"] is False


def test_check_privacy_finds_contact_details():
    assert post("check_privacy", {"answer": "3日以内に返送してください"}, "p1").json()["ok"]
    found = post("check_privacy", {"answer": "090-0000-0000 へお電話ください"}, "p2").json()
    assert found == {"ok": False, "found": 1}
