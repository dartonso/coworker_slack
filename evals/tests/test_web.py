"""Mission Control pages: grouped index, reports, and the approval flow behind the simulated SSO."""
import json

from fastapi.testclient import TestClient

from core import store
from handlers.web import app as web


class StubResponse:
    def __init__(self, code, body):
        self.status_code, self._body = code, body

    def json(self):
        return self._body


class StubMM:
    def __init__(self):
        self.posted = []

        class Http:
            async def get(_, path):
                return StubResponse(200, {"username": path.rsplit("/", 1)[1], "is_bot": False}) \
                    if "nobody" not in path else StubResponse(404, {})
        self.http = Http()

    async def reply(self, msg, text):
        self.posted.append((msg.channel_id, msg.thread_root, text))


class StubTools:
    def __init__(self):
        self.calls = []

    async def call(self, name, **args):
        self.calls.append((name, args))
        store.decide_approval(args["approval_id"], "executed", None, "merged acme/sessions#2 into main")
        return {"result": "merged acme/sessions#2 into main", "url": "http://gitea/acme/sessions/pulls/2"}


def test_pages_and_approval_flow(monkeypatch):
    mm, tools = StubMM(), StubTools()
    monkeypatch.setitem(web.live, "mm", mm)
    monkeypatch.setitem(web.live, "tools", tools)
    store.create_feature("Reliable retries", area="Reliability")
    rid = store.save_report("Escalations", {"dataset": "tickets", "group_by": "topic", "question": "q", "contains": "",
                                            "filter": "", "total": 3, "of": 9, "other": 0, "stale": False,
                                            "groups": [{"key": "double charge", "count": 3,
                                                        "examples": [{"title": "t", "url": "u"}]}]})
    a = store.create_approval("merge_pr", "Merge acme/sessions#2: fix", "http://gitea/acme/sessions/pulls/2",
                              {"repo": "acme/sessions", "number": 2, "head_branch": "coworker/x", "base_branch": "main",
                               "author": "coworker", "head_sha": "s", "mergeable": True, "message": ""},
                              "sam.lee", "c1", "root1", "acme")
    c = TestClient(web.app)   # no context manager: the lifespan (MCP, Mattermost) is not started

    page = c.get("/").text
    assert "Reliability" in page and "Reliable retries" in page
    assert "double charge" in c.get(f"/reports/{rid}").text

    p = c.get(f"/approve/{a['id']}").text
    assert "Approval needed" in p and "Sign in with company SSO" in p and "Approve</button>" not in p
    r = c.post(f"/approve/{a['id']}", data={"decision": "approve"}, follow_redirects=False)
    assert r.headers["location"].startswith("/sso")                       # must sign in first
    assert "Simulated sign-in" in c.get("/sso?next=/approve/x").text

    own = TestClient(web.app)                                             # the requester can't approve their own
    own.post("/sso", data={"username": "sam.lee", "password": "x", "next": "/"})
    r = own.post(f"/approve/{a['id']}", data={"decision": "approve"}, follow_redirects=False)
    assert r.headers["location"].endswith("?error=own") and store.get_approval(a["id"])["state"] == "pending"
    assert "someone else has to approve it" in own.get(f"/approve/{a['id']}").text and not tools.calls
    assert not store.decide_approval(a["id"], "approved", "SAM.LEE")      # enforced in the store too

    bad = c.post("/sso", data={"username": "nobody", "password": "x", "next": "/"}, follow_redirects=False)
    assert bad.status_code == 401
    ok = c.post("/sso", data={"username": "@Maria.Chen", "password": "anything", "next": f"/approve/{a['id']}"},
                follow_redirects=False)
    assert ok.status_code == 303 and "foo_sso" in ok.headers["set-cookie"]
    assert "Signed in as <strong>@maria.chen" in c.get(f"/approve/{a['id']}").text

    c.post(f"/approve/{a['id']}", data={"decision": "approve"})
    done = store.get_approval(a["id"])
    assert done["state"] == "executed" and done["decided_by"] == "maria.chen"
    assert tools.calls == [("execute_approval", {"approval_id": a["id"]})]
    assert "Approved by @maria.chen" in c.get(f"/approve/{a['id']}").text   # green confirmation
    assert mm.posted == [("c1", "root1", "✅ @maria.chen approved it: merged acme/sessions#2 into main. "
                                         "[acme/sessions#2](http://gitea/acme/sessions/pulls/2)")]
    c.post(f"/approve/{a['id']}", data={"decision": "approve"})           # a second click does nothing
    assert len(tools.calls) == 1

    forged = TestClient(web.app)
    forged.cookies.set("foo_sso", "admin|9999999999|deadbeef")
    assert "Signed in as" not in forged.get(f"/approve/{a['id']}").text
    json.dumps(done)
