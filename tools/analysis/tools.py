"""MCP tool for data questions: count records from a dataset and publish the result as a report page."""
from core import config, store
from core.http import SourceUnavailable
from tools.analysis import grouping
from tools.gitea import client as gitea
from tools.mattermost import client as mattermost
from tools.redmine import client as redmine
from tools.registry import mcp_tool


@mcp_tool
def create_data_report(dataset: str, group_by: str, title: str, question: str = "", contains: str = "",
                       filter_field: str = "", filter_value: str = "", requested_by: str = "",
                       thread_url: str = "") -> dict:
    """Count records by a field and publish the result as a report page in Mission Control.

    dataset: tickets (all Redmine issues), prs (all Gitea pull requests), chat (messages matching `contains`).
    group_by: see grouping.FIELDS; `topic` collapses per-customer/per-service variants of the same subject.
    """
    if dataset not in grouping.FIELDS:
        raise ValueError("dataset must be tickets, prs or chat")
    if dataset == "chat" and not contains.strip():
        raise ValueError("chat analysis needs a keyword in `contains`")
    load = {"tickets": redmine.tickets_dataset, "prs": gitea.prs_dataset}.get(dataset) or \
        (lambda: mattermost.chat_dataset(contains))
    d = load()
    if d.get("unavailable"):
        raise RuntimeError(f"{dataset} data is unavailable: {d.get('error')}")
    try:
        services = [r["repo"].split("/")[-1] for r in gitea.list_repos()]
    except (SourceUnavailable, KeyError):
        services = []
    result = grouping.run(dataset, d["rows"], group_by, contains, filter_field, filter_value, services=services)
    payload = {"dataset": dataset, "group_by": group_by, "question": question, "contains": contains,
               "filter": f"{filter_field} = {filter_value}" if filter_field else "", **result,
               "stale": bool(d.get("stale"))}
    rid = store.save_report(title, payload, requested_by or None, thread_url or None)
    return {"report_url": f"{config.APP_URL}/reports/{rid}", "total": result["total"], "of": result["of"],
            "top": [{"key": g["key"], "count": g["count"]} for g in result["groups"][:8]], "other": result["other"]}
