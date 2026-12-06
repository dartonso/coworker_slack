import pytest

from core import http, store
from tools.gitea.client import find_pr_refs
from tools.gitea.workers import check_findings


def test_pr_refs():
    assert find_pr_refs("see http://localhost:3000/acme/sessions/pulls/1") == [("acme/sessions", 1)]
    assert find_pr_refs("review acme/sessions#1 and acme/auth PR 2") == [("acme/sessions", 1), ("acme/auth", 2)]


def test_version_conflict_and_supersede():
    f, created = store.create_feature("Reliable session retries")
    assert created and store.create_feature("reliable session retries")[1] is False
    a = store.add_criterion(f["id"], "A", 0)
    with pytest.raises(store.VersionConflict):
        store.add_criterion(f["id"], "B", 0)
    b = store.add_criterion(f["id"], "B", 1, supersedes_id=a["id"])
    active = store.criteria_for(f["id"], active_only=True)
    assert [c["id"] for c in active] == [b["id"]]


def test_duplicate_event_ignored():
    assert store.first_time_seen("post-1") is True
    assert store.first_time_seen("post-1") is False


def test_findings_are_checked_against_inputs():
    criteria = [{"id": 1, "text": "A", "version": 1}, {"id": 2, "text": "B", "version": 2}]
    out = {"findings": [
        {"criterion_id": 1, "verdict": "supported", "explanation": "ok", "evidence": [{"path": "src/nope.py", "hunk": "x"}]},
        {"criterion_id": 99, "verdict": "conflicts", "explanation": "?", "evidence": []}], "notes": ""}
    findings, notes = check_findings(out, criteria, ["src/retry.py"], truncated=True)
    assert [f["verdict"] for f in findings] == ["insufficient_evidence", "insufficient_evidence"]
    assert "truncated" in notes


def test_unavailable_source_falls_back(monkeypatch):
    calls = {"n": 0}

    def flaky():
        calls["n"] += 1
        if calls["n"] > 1:
            raise http.SourceUnavailable("down")
        return {"title": "t"}
    assert http.cached("k", flaky, ttl=0) == {"title": "t"}
    v = http.cached("k", flaky, ttl=0)
    assert v["stale"] is True and v["title"] == "t"
    assert http.cached("other", lambda: (_ for _ in ()).throw(http.SourceUnavailable("x")))["unavailable"]


def test_schema_is_made_strict_for_structured_outputs():
    from core.llm import strict_schema
    from tools.gitea.workers import REVIEW_SCHEMA
    s = strict_schema(REVIEW_SCHEMA)
    assert s["additionalProperties"] is False
    assert s["properties"]["findings"]["items"]["additionalProperties"] is False
    assert s["properties"]["findings"]["items"]["properties"]["evidence"]["items"]["additionalProperties"] is False
    assert "additionalProperties" not in REVIEW_SCHEMA  # original untouched


def test_reset_clears_mission_control(tmp_path, monkeypatch):
    from core import config, store
    monkeypatch.setattr(config, "DB_PATH", str(tmp_path / "t.db"))
    store.init()
    store.create_feature("X")
    store.first_time_seen("p1")
    store.reset()
    assert store.list_features() == [] and store.first_time_seen("p1")


def test_topic_merges_customer_and_service_variants():
    from tools.analysis.grouping import customer, run, topic
    assert topic("Contoso: double charge on renewal") == topic("Fabrikam: double charge on renewal")
    assert topic("Upgrade partner-api to the new base image", ["partner-api"]) == "upgrade <service> to the new base image"
    assert customer("Escalating: enterprise customer Litware reports data missing from their export") == "Litware"
    rows = [{"subject": "A: x", "month": "2026-01", "url": "u"}, {"subject": "B: x", "month": "2026-02", "url": "u"}]
    r = run("tickets", [{**x, "project": "", "tracker": "", "status": "", "priority": ""} for x in rows], "topic")
    assert r["groups"][0] == {"key": "x", "count": 2, "examples": r["groups"][0]["examples"]} and r["total"] == 2


def test_features_are_grouped_by_area(tmp_path, monkeypatch):
    from core import config, store
    monkeypatch.setattr(config, "DB_PATH", str(tmp_path / "t.db"))
    store.init()
    store.create_feature("B", area="Payments")
    store.create_feature("A", area="Customer data")
    store.create_feature("C")
    assert [(f["area"], f["name"]) for f in store.list_features()] == [
        ("Customer data", "A"), ("Other", "C"), ("Payments", "B")]


def test_second_check_drops_a_claim_the_code_does_not_support():
    import asyncio
    from evals.tests.conftest import FakeLLM
    from tools.gitea.workers import verify_claims
    rejected = asyncio.run(verify_claims(FakeLLM(verify={"rejected": [1]}), "diff", ["real problem", "made up problem"]))
    assert rejected == {1}
    assert asyncio.run(verify_claims(FakeLLM(verify={"rejected": [7]}), "d", ["a"])) == set()


def test_journey_tool_check_and_judge_verdict(monkeypatch):
    from evals import judge as j
    from evals.user_journeys import check_tools
    call = lambda name, out="{}": {"name": name, "output": out}   # noqa: E731
    assert check_tools(["create_ticket"], [call("list_ticket_projects"), call("create_ticket")]) == (True, "as expected")
    ok, detail = check_tools([], [call("search_all_sources"), call("create_ticket")])
    assert not ok and "unexpected write create_ticket" in detail
    assert check_tools([], [call("create_ticket", '{"draft_saved": true}')])[0]      # a draft is not a write
    ok, detail = check_tools(["merge_pull_request"], [call("get_pull_request")])
    assert not ok and "missing merge_pull_request" in detail

    seen = {}

    class FakeClaude:
        async def structured(self, model, system, user, name, schema, max_tokens=2000):
            seen["user"] = user
            j.observe.model(model, name, 1000, 100, 5)
            return {c: {"pass": c != "style", "reason": "r"} for c in j.CRITERIA}
    monkeypatch.setattr(j, "Claude", FakeClaude)
    run = {"status": "ok", "trace": [{"kind": "guard", "verdict": "ok", "reason": ""},
                                     {"kind": "tool", "name": "create_ticket", "input": "{}", "ok": True,
                                      "output": '{"url": "http://tracker/issues/7"}'}]}
    v = j.judge(["@person: hi"], "yes", run, ["✅ Opened [#7](http://tracker/issues/7)."])
    assert v["pass"] is False and v["criteria"]["style"]["pass"] is False and v["cost"] > 0
    assert "create_ticket" in seen["user"] and "issues/7" in seen["user"] and "@person: hi" in seen["user"]
