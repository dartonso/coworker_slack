"""Deterministic analysis over flat rows: filter, group, count. The model chooses the question; code does the maths."""
import re
from collections import Counter

FIELDS = {
    "tickets": ["project", "tracker", "status", "priority", "month", "topic", "customer"],
    "prs": ["repo", "state", "author", "month", "topic"],
    "chat": ["channel", "user", "month", "topic"],
}
TEXT = {"tickets": "subject", "prs": "title", "chat": "subject"}


def topic(text, services=()):
    """Collapse per-customer / per-service variants: 'Contoso: double charge on renewal' -> 'double charge on renewal'."""
    t = re.sub(r"^(escalating:\s*)?enterprise customer \S+( \S+)? reports\s+", "", text.strip(), flags=re.I)
    t = re.sub(r"^[\w .&'-]{1,30}:\s+", "", t)                 # 'Contoso: ...', 'sessions: ...'
    for name in sorted(services, key=len, reverse=True):         # 'Upgrade partner-api to ...' -> '<service>'
        t = re.sub(rf"(?<![\w-]){re.escape(name)}(?![\w-])", "<service>", t)
    t = re.sub(r"\d+", "N", t)
    return t.strip().rstrip(".").lower()


def customer(text):
    m = re.match(r"^(?:(?i:escalating:\s*enterprise customer)\s+)?([A-Z][\w&'-]*(?: [A-Z][\w&'-]*)?)(?::| reports)", text.strip())
    return m.group(1) if m else ""


def run(dataset, rows, group_by, contains="", filter_field="", filter_value="", limit=15, services=()):
    if group_by not in FIELDS[dataset]:
        raise ValueError(f"{dataset} can be grouped by {', '.join(FIELDS[dataset])}")
    text = TEXT[dataset]
    out = []
    for r in rows:
        r = {**r, "topic": topic(r[text], services)}
        if dataset == "tickets":
            r["customer"] = customer(r[text])
        if contains and not all(w in r[text].lower() for w in contains.lower().split()):
            continue
        if filter_field and str(r.get(filter_field, "")).lower() != filter_value.lower():
            continue
        out.append(r)
    counts = Counter(r[group_by] or "(none)" for r in out)
    order = sorted(counts.items(), key=lambda kv: kv[0]) if group_by == "month" else counts.most_common()
    groups = [{"key": k, "count": n, "examples": [{"title": r[text], "url": r["url"]} for r in out
                                                   if (r[group_by] or "(none)") == k][:3]} for k, n in order]
    return {"total": len(out), "of": len(rows), "groups": groups[:limit if group_by != "month" else 60],
            "other": sum(g["count"] for g in groups[limit:]) if group_by != "month" else 0}
