"""SQLite store. Source systems own their records; this owns feature cards and what the coworker did."""
import json
import re
import sqlite3
from contextlib import contextmanager
from datetime import datetime, timezone
from pathlib import Path

from core import config

SCHEMA = """
CREATE TABLE IF NOT EXISTS features (
  id TEXT PRIMARY KEY, name TEXT NOT NULL UNIQUE COLLATE NOCASE, summary TEXT NOT NULL DEFAULT '',
  version INTEGER NOT NULL DEFAULT 0, created_by TEXT, source_url TEXT, created_at TEXT NOT NULL,
  area TEXT NOT NULL DEFAULT 'Other');
CREATE TABLE IF NOT EXISTS sources (
  id INTEGER PRIMARY KEY, feature_id TEXT NOT NULL REFERENCES features(id), kind TEXT NOT NULL,
  native_id TEXT NOT NULL, url TEXT, title TEXT, role TEXT NOT NULL DEFAULT 'context',
  parent_id INTEGER REFERENCES sources(id), created_at TEXT NOT NULL,
  UNIQUE(feature_id, kind, native_id));
CREATE TABLE IF NOT EXISTS criteria (
  id INTEGER PRIMARY KEY, feature_id TEXT NOT NULL REFERENCES features(id), version INTEGER NOT NULL,
  text TEXT NOT NULL, source_url TEXT, author TEXT, status TEXT NOT NULL DEFAULT 'active',
  superseded_by INTEGER REFERENCES criteria(id), is_fixture INTEGER NOT NULL DEFAULT 0, created_at TEXT NOT NULL);
CREATE TABLE IF NOT EXISTS reviews (
  id INTEGER PRIMARY KEY, feature_id TEXT NOT NULL REFERENCES features(id), repo TEXT NOT NULL,
  pr_number INTEGER NOT NULL, commit_sha TEXT NOT NULL, definition_version INTEGER NOT NULL,
  verdict TEXT NOT NULL, summary TEXT NOT NULL, findings TEXT NOT NULL, notes TEXT,
  requested_by TEXT, thread_url TEXT, created_at TEXT NOT NULL);
CREATE TABLE IF NOT EXISTS actions (
  key TEXT PRIMARY KEY, kind TEXT NOT NULL, state TEXT NOT NULL, feature_id TEXT, payload TEXT,
  external_id TEXT, result TEXT, requested_by TEXT, channel_id TEXT, root_id TEXT,
  created_at TEXT NOT NULL, updated_at TEXT NOT NULL);
CREATE TABLE IF NOT EXISTS events (post_id TEXT PRIMARY KEY, created_at TEXT NOT NULL);
CREATE TABLE IF NOT EXISTS runs (
  id INTEGER PRIMARY KEY, post_id TEXT, user TEXT, text TEXT, intent TEXT, feature_id TEXT, status TEXT NOT NULL,
  error TEXT, duration_ms INTEGER, tools TEXT NOT NULL DEFAULT '[]', models TEXT NOT NULL DEFAULT '[]',
  created_at TEXT NOT NULL, replies TEXT NOT NULL DEFAULT '[]', trace TEXT NOT NULL DEFAULT '[]');
CREATE TABLE IF NOT EXISTS approvals (
  id TEXT PRIMARY KEY, kind TEXT NOT NULL, title TEXT NOT NULL, url TEXT, payload TEXT NOT NULL,
  state TEXT NOT NULL, requested_by TEXT, channel_id TEXT, root_id TEXT, team TEXT,
  decided_by TEXT, decided_at TEXT, result TEXT, created_at TEXT NOT NULL);
CREATE TABLE IF NOT EXISTS reports (
  id TEXT PRIMARY KEY, title TEXT NOT NULL, payload TEXT NOT NULL, requested_by TEXT, thread_url TEXT,
  created_at TEXT NOT NULL);
CREATE TABLE IF NOT EXISTS activity (
  id INTEGER PRIMARY KEY, feature_id TEXT NOT NULL REFERENCES features(id), text TEXT NOT NULL,
  url TEXT, actor TEXT, created_at TEXT NOT NULL);
"""


class VersionConflict(Exception):
    pass


def now() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


def slug(name: str) -> str:
    return re.sub(r"[^a-z0-9]+", "-", name.lower()).strip("-")[:60] or "feature"


@contextmanager
def db():
    Path(config.DB_PATH).parent.mkdir(parents=True, exist_ok=True)
    conn = sqlite3.connect(config.DB_PATH, timeout=10)
    conn.row_factory = sqlite3.Row
    conn.execute("PRAGMA foreign_keys = ON")
    conn.execute("PRAGMA journal_mode = WAL")
    try:
        yield conn
        conn.commit()
    except Exception:
        conn.rollback()
        raise
    finally:
        conn.close()


def init():
    with db() as c:
        c.executescript(SCHEMA)
        cols = {r[1] for r in c.execute("PRAGMA table_info(features)")}
        if "area" not in cols:   # databases from before areas existed
            c.execute("ALTER TABLE features ADD COLUMN area TEXT NOT NULL DEFAULT 'Other'")
        if "replies" not in {r[1] for r in c.execute("PRAGMA table_info(runs)")}:
            c.execute("ALTER TABLE runs ADD COLUMN replies TEXT NOT NULL DEFAULT '[]'")
        if "trace" not in {r[1] for r in c.execute("PRAGMA table_info(runs)")}:
            c.execute("ALTER TABLE runs ADD COLUMN trace TEXT NOT NULL DEFAULT '[]'")


def reset():
    """Forget everything Mission Control knows (cards, requirements, reviews, actions, runs).

    Part of the full reset, which also restores Mattermost, Gitea, Redmine and BookStack to the original seed.
    """
    with db() as c:
        for t in ("activity", "runs", "actions", "reviews", "criteria", "sources", "features", "events",
                  "approvals", "reports"):
            c.execute(f"DELETE FROM {t}")


def _rows(cur):
    return [dict(r) for r in cur.fetchall()]


def _row(cur):
    r = cur.fetchone()
    return dict(r) if r else None


# ── features ────────────────────────────────────────────────────────────────

def create_feature(name, summary="", actor=None, source_url=None, area=""):
    fid = slug(name)
    with db() as c:
        existing = _row(c.execute("SELECT * FROM features WHERE id=? OR name=?", (fid, name)))
        if existing:
            return existing, False
        c.execute("INSERT INTO features (id,name,summary,created_by,source_url,created_at,area) VALUES (?,?,?,?,?,?,?)",
                  (fid, name.strip(), summary.strip(), actor, source_url, now(), (area or "Other").strip()))
        _activity(c, fid, f"Feature created by @{actor}" if actor else "Feature created", source_url, actor)
        return _row(c.execute("SELECT * FROM features WHERE id=?", (fid,))), True


def get_feature(fid):
    with db() as c:
        return _row(c.execute("SELECT * FROM features WHERE id=?", (fid,)))


def list_features():
    with db() as c:
        return _rows(c.execute("SELECT * FROM features ORDER BY area, created_at"))


def find_feature_by_name(text):
    """Feature whose name appears in text (longest match wins)."""
    t = text.lower()
    hits = [f for f in list_features() if f["name"].lower() in t or f["id"] in t]
    return max(hits, key=lambda f: len(f["name"])) if hits else None


def find_feature_by_source(kind, native_id):
    with db() as c:
        return _row(c.execute(
            "SELECT f.* FROM features f JOIN sources s ON s.feature_id=f.id WHERE s.kind=? AND s.native_id=? "
            "ORDER BY s.created_at LIMIT 1", (kind, str(native_id))))


# ── sources ─────────────────────────────────────────────────────────────────

def link_source(feature_id, kind, native_id, url=None, title=None, role="context", parent_id=None):
    with db() as c:
        c.execute("INSERT INTO sources (feature_id,kind,native_id,url,title,role,parent_id,created_at) "
                  "VALUES (?,?,?,?,?,?,?,?) ON CONFLICT(feature_id,kind,native_id) DO UPDATE SET "
                  "url=COALESCE(excluded.url,url), title=COALESCE(excluded.title,title), role=excluded.role, "
                  "parent_id=COALESCE(excluded.parent_id,parent_id)",
                  (feature_id, kind, str(native_id), url, title, role, parent_id, now()))
        return _row(c.execute("SELECT * FROM sources WHERE feature_id=? AND kind=? AND native_id=?",
                              (feature_id, kind, str(native_id))))


def sources_for(feature_id, kind=None):
    with db() as c:
        q, a = "SELECT * FROM sources WHERE feature_id=?", [feature_id]
        if kind:
            q, a = q + " AND kind=?", a + [kind]
        return _rows(c.execute(q + " ORDER BY created_at, id", a))


# ── criteria / decisions ───────────────────────────────────────────────────

def add_criterion(feature_id, text, expected_version, source_url=None, author=None,
                  supersedes_id=None, is_fixture=False):
    """Append a requirement and advance the definition version atomically."""
    with db() as c:
        c.execute("BEGIN IMMEDIATE")
        f = _row(c.execute("SELECT * FROM features WHERE id=?", (feature_id,)))
        if not f:
            raise KeyError(feature_id)
        if f["version"] != expected_version:
            raise VersionConflict(f"definition is at v{f['version']}, expected v{expected_version}")
        new_version = f["version"] + 1
        cid = c.execute("INSERT INTO criteria (feature_id,version,text,source_url,author,is_fixture,created_at) "
                        "VALUES (?,?,?,?,?,?,?)",
                        (feature_id, new_version, text.strip(), source_url, author, int(is_fixture), now())).lastrowid
        if supersedes_id:
            c.execute("UPDATE criteria SET status='superseded', superseded_by=? WHERE id=? AND feature_id=?",
                      (cid, supersedes_id, feature_id))
        c.execute("UPDATE features SET version=? WHERE id=?", (new_version, feature_id))
        who = f"@{author}" if author else "demo setup"
        _activity(c, feature_id, f"v{new_version}: requirement recorded by {who}", source_url, author)
        return _row(c.execute("SELECT * FROM criteria WHERE id=?", (cid,)))


def criteria_for(feature_id, active_only=False):
    with db() as c:
        q = "SELECT * FROM criteria WHERE feature_id=?" + (" AND status='active'" if active_only else "")
        return _rows(c.execute(q + " ORDER BY version", (feature_id,)))


# ── reviews ─────────────────────────────────────────────────────────────────

def save_review(feature_id, repo, pr_number, commit_sha, definition_version, verdict, summary, findings,
                notes=None, requested_by=None, thread_url=None):
    with db() as c:
        rid = c.execute("INSERT INTO reviews (feature_id,repo,pr_number,commit_sha,definition_version,verdict,summary,"
                        "findings,notes,requested_by,thread_url,created_at) VALUES (?,?,?,?,?,?,?,?,?,?,?,?)",
                        (feature_id, repo, int(pr_number), commit_sha, definition_version, verdict, summary,
                         json.dumps(findings), notes, requested_by, thread_url, now())).lastrowid
        _activity(c, feature_id, f"{repo}#{pr_number} reviewed against v{definition_version}: {verdict}",
                  thread_url, requested_by)
        return get_review(rid, c)


def get_review(rid, c=None):
    def q(conn):
        r = _row(conn.execute("SELECT * FROM reviews WHERE id=?", (rid,)))
        if r:
            r["findings"] = json.loads(r["findings"])
        return r
    if c:
        return q(c)
    with db() as conn:
        return q(conn)


def reviews_for(feature_id, repo=None, pr_number=None):
    with db() as c:
        q, a = "SELECT * FROM reviews WHERE feature_id=?", [feature_id]
        if repo:
            q, a = q + " AND repo=? AND pr_number=?", a + [repo, int(pr_number)]
        rows = _rows(c.execute(q + " ORDER BY id DESC", a))
    for r in rows:
        r["findings"] = json.loads(r["findings"])
    return rows


# ── actions (confirmations, idempotency) ───────────────────────────────────

def get_action(key):
    with db() as c:
        r = _row(c.execute("SELECT * FROM actions WHERE key=?", (key,)))
    if r and r["payload"]:
        r["payload"] = json.loads(r["payload"])
    return r


def put_action(key, kind, state, feature_id=None, payload=None, requested_by=None, channel_id=None, root_id=None):
    with db() as c:
        c.execute("INSERT INTO actions (key,kind,state,feature_id,payload,requested_by,channel_id,root_id,created_at,"
                  "updated_at) VALUES (?,?,?,?,?,?,?,?,?,?) ON CONFLICT(key) DO UPDATE SET state=excluded.state, "
                  "payload=excluded.payload, updated_at=excluded.updated_at",
                  (key, kind, state, feature_id, json.dumps(payload) if payload is not None else None, requested_by,
                   channel_id, root_id, now(), now()))
    return get_action(key)


def update_action(key, **fields):
    fields["updated_at"] = now()
    if "payload" in fields and fields["payload"] is not None:
        fields["payload"] = json.dumps(fields["payload"])
    with db() as c:
        c.execute(f"UPDATE actions SET {', '.join(f'{k}=?' for k in fields)} WHERE key=?", [*fields.values(), key])
    return get_action(key)


def mark_waiting(root_id, channel_id, user):
    """The coworker asked a question in this thread: a plain reply (no @mention) should still reach it."""
    put_action(f"wait:{root_id}", "waiting", "awaiting_confirmation", None, None, user, channel_id, root_id)


def clear_waiting(root_id):
    with db() as c:
        c.execute("UPDATE actions SET state='answered', updated_at=? WHERE key=?", (now(), f"wait:{root_id}"))


def pending_action_in_thread(root_id, kind=None):
    """Latest ticket/fix action in a thread that is awaiting confirmation (or already done)."""
    kinds = (kind,) if kind else ("ticket", "fix")
    marks = ",".join("?" * len(kinds))
    with db() as c:
        r = _row(c.execute(f"SELECT key FROM actions WHERE root_id=? AND kind IN ({marks}) AND state IN "
                           "('awaiting_confirmation','pending_reconciliation','done') "
                           "ORDER BY created_at DESC, rowid DESC LIMIT 1", (root_id, *kinds)))
    return get_action(r["key"]) if r else None


# ── events (dedupe) & activity ─────────────────────────────────────────────

def first_time_seen(post_id) -> bool:
    with db() as c:
        return c.execute("INSERT OR IGNORE INTO events (post_id,created_at) VALUES (?,?)",
                         (post_id, now())).rowcount == 1


def _activity(c, feature_id, text, url=None, actor=None):
    c.execute("INSERT INTO activity (feature_id,text,url,actor,created_at) VALUES (?,?,?,?,?)",
              (feature_id, text, url, actor, now()))


def add_activity(feature_id, text, url=None, actor=None):
    with db() as c:
        _activity(c, feature_id, text, url, actor)


def activity_for(feature_id, limit=20):
    with db() as c:
        return _rows(c.execute("SELECT * FROM activity WHERE feature_id=? ORDER BY id DESC LIMIT ?",
                               (feature_id, limit)))


def save_run(run, status, error=None):
    with db() as c:
        c.execute("INSERT INTO runs (post_id,user,text,intent,feature_id,status,error,duration_ms,tools,models,"
                  "created_at,replies,trace) VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?)",
                  (run["post_id"], run["user"], run["text"], run["intent"], run["feature_id"], status,
                   (error or "")[:500] or None, run.get("duration_ms"), json.dumps(run["tools"]),
                   json.dumps(run["models"]), now(), json.dumps(run.get("replies", [])),
                   json.dumps(run.get("trace", []), default=str)))


def recent_runs(limit=50):
    with db() as c:
        return _rows(c.execute("SELECT * FROM runs ORDER BY id DESC LIMIT ?", (limit,)))


def state_stamp() -> str:
    """Cheap change marker for dashboard polling."""
    with db() as c:
        r = c.execute("SELECT (SELECT COUNT(*) FROM activity)||'-'||(SELECT COALESCE(MAX(id),0) FROM activity)||'-'||(SELECT COALESCE(MAX(id),0) FROM runs)").fetchone()
    return r[0]


# ── approvals (second layer for critical actions) & reports ───────────────

def _id(prefix):
    import secrets
    return f"{prefix}-{secrets.token_urlsafe(6)}"


def create_approval(kind, title, url, payload, requested_by, channel_id, root_id, team):
    aid = _id("ap")
    with db() as c:
        c.execute("INSERT INTO approvals (id,kind,title,url,payload,state,requested_by,channel_id,root_id,team,created_at)"
                  " VALUES (?,?,?,?,?,'pending',?,?,?,?,?)",
                  (aid, kind, title, url, json.dumps(payload), requested_by, channel_id, root_id, team, now()))
    return get_approval(aid)


def get_approval(aid):
    with db() as c:
        r = _row(c.execute("SELECT * FROM approvals WHERE id=?", (aid,)))
    if r:
        r["payload"] = json.loads(r["payload"])
    return r


def decide_approval(aid, state, by, result=None):
    """pending -> approved/rejected (once); approved -> executed/failed."""
    allowed = {"approved": "pending", "rejected": "pending", "executed": "approved", "failed": "approved"}
    with db() as c:
        # Separation of duties: the person who asked for a critical action cannot approve it themselves.
        own = " AND (requested_by IS NULL OR lower(requested_by) != lower(?))" if state == "approved" else ""
        cur = c.execute("UPDATE approvals SET state=?, decided_by=COALESCE(decided_by, ?), decided_at=COALESCE("
                        "decided_at, ?), result=? WHERE id=? AND state=?" + own,
                        (state, by, now(), result, aid, allowed[state], *((by,) if own else ())))
        return cur.rowcount == 1


def recent_approvals(limit=30):
    with db() as c:
        return _rows(c.execute("SELECT * FROM approvals ORDER BY created_at DESC LIMIT ?", (limit,)))


def save_report(title, payload, requested_by=None, thread_url=None):
    rid = _id("rp")
    with db() as c:
        c.execute("INSERT INTO reports (id,title,payload,requested_by,thread_url,created_at) VALUES (?,?,?,?,?,?)",
                  (rid, title, json.dumps(payload), requested_by, thread_url, now()))
    return rid


def get_report(rid):
    with db() as c:
        r = _row(c.execute("SELECT * FROM reports WHERE id=?", (rid,)))
    if r:
        r["payload"] = json.loads(r["payload"])
    return r


def recent_reports(limit=30):
    with db() as c:
        return _rows(c.execute("SELECT id,title,requested_by,created_at FROM reports ORDER BY created_at DESC LIMIT ?",
                               (limit,)))
