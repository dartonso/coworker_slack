"""Orchestrator tools for tickets. Host rule: a ticket is only created after the person said yes."""
import hashlib

from main_agent.context import S, Run, obj, require_yes
from tools.gitea import client as gitea

TOOLS = [
    {"name": "list_ticket_projects", "description": "Redmine projects tickets can go to (Engineering, Finance "
     "Requests, IT Helpdesk, Legal Requests, ...), with identifiers.", "input_schema": obj({})},
    {"name": "create_ticket", "description": "Create a Redmine ticket in the right project (identifier from "
     "list_ticket_projects; default Engineering). Only after the person said yes to opening it; "
     "fill the fields from the thread.",
     "input_schema": obj({"project": S, "tracker": {"type": "string", "enum": ["Bug", "Feature", "Support"]},
                          "subject": S, "observed": S, "expected": S, "acceptance": S, "feature_id": S, "pr": S},
                         ["tracker", "subject", "observed", "expected", "acceptance"])},
]


async def list_ticket_projects(run: Run):
    return await run.tools.call("list_ticket_projects")


async def create_ticket(run: Run, tracker, subject, observed, expected, acceptance, project="", feature_id="", pr=""):
    msg = run.msg
    require_yes(msg, "Tickets are only created after the person says yes. Ask first, e.g. "
                     "'Should I open a Finance Requests ticket for this?'.")
    refs = gitea.find_pr_refs(pr) if pr else []
    desc = [f"**Observed:** {observed}", f"**Expected:** {expected}", f"**Done when:** {acceptance}",
            f"**Discussion:** {msg.link()}"]
    if refs:
        desc.append(f"**Pull request:** {gitea.pr_url(*refs[0])}")
    desc.append(f"_Requested by @{msg.user} in Mattermost, handled by @coworker._")
    key = f"ticket:{msg.thread_root}:{hashlib.sha1(subject.encode()).hexdigest()[:8]}"
    return await run.tools.call("create_ticket", action_key=key, feature_id=feature_id, project=project or "eng",
                                tracker=tracker, subject=subject, description="\n\n".join(desc),
                                pr_repo=refs[0][0] if refs else "", pr_number=refs[0][1] if refs else 0,
                                actor=msg.user)
