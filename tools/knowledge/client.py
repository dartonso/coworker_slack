"""Reading across every system: find links in text and open any link or id, whichever system it belongs to."""
import re

from core import config
from core.http import SourceUnavailable
from tools.bookstack import client as bookstack
from tools.gitea import client as gitea
from tools.mattermost import client as mattermost
from tools.redmine import client as redmine


def _host(url):
    return re.escape(re.sub(r"^https?://", "", url.rstrip("/")))


def find_links(text):
    """Links in text that read_ref can read, in order, without duplicates."""
    pats = [rf"https?://{_host(u)}/[^\s)>\]]+" for u in
            (config.REDMINE_URL, config.GITEA_URL, config.BOOKSTACK_URL, config.MATTERMOST_URL)]
    found = []
    for m in re.finditer("|".join(pats), text or ""):
        if m[0] not in found:
            found.append(m[0].rstrip(".,;"))
    return found


def read_ref(ref):
    """Read one thing by its link or id: a Redmine ticket (URL or #N), a Gitea PR, issue, file or repo
    (URL or owner/repo#N), a BookStack book or page, or a Mattermost message (with its whole thread)."""
    ref = ref.strip().rstrip(".,;")
    path = lambda base: re.match(rf"https?://{_host(base)}/(.*)", ref)   # noqa: E731
    if m := path(config.REDMINE_URL):
        if n := re.match(r"issues/(\d+)", m[1]):
            return redmine.read_issue(int(n[1]))
    elif m := path(config.GITEA_URL):
        parts = m[1].split("/", 2)
        if len(parts) >= 2:
            repo, rest = "/".join(parts[:2]), parts[2] if len(parts) > 2 else ""
            if n := re.match(r"pulls/(\d+)", rest):
                return gitea.read_pr(repo, int(n[1]))
            if n := re.match(r"issues/(\d+)", rest):
                return gitea.read_issue(repo, int(n[1]))
            if rest.startswith("src/"):
                return gitea.read_path(repo, rest) or {"kind": "not_found", "ref": ref}
            if not rest:
                return gitea.read_repo(repo)
    elif m := path(config.BOOKSTACK_URL):
        if b := re.match(r"books/([^/?#]+)(?:/page/([^/?#]+))?", m[1]):
            return bookstack.read_book_or_page(b[1], b[2])
    elif m := path(config.MATTERMOST_URL):
        if p := re.match(r"([^/]+)/pl/(\w+)", m[1]):
            return mattermost.read_thread(p[1], p[2])
    elif m := re.fullmatch(r"([\w.-]+/[\w.-]+)\s*#(\d+)", ref):
        try:   # owner/repo#N: a PR, or else an issue
            return gitea.read_pr(m[1], int(m[2]))
        except SourceUnavailable:
            return gitea.read_issue(m[1], int(m[2]))
    elif m := re.fullmatch(r"(?:redmine\s*|ticket\s*|issue\s*)?#?(\d+)", ref, re.I):
        return redmine.read_issue(int(m[1]))
    elif re.fullmatch(r"[\w.-]+/[\w.-]+", ref):
        return gitea.read_repo(ref)
    raise ValueError(f"Don't know how to open {ref!r}: give a link from Redmine, Gitea, BookStack or Mattermost, "
                     "owner/repo#N, owner/repo or a Redmine ticket number")
