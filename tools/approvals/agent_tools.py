"""No orchestrator tools of its own: other tools call ask_for_approval for critical actions (merge, push to
someone else's branch). The person approves on Mission Control (/approve/<id>), which runs execute_approval."""
from main_agent.context import Run

TOOLS = []


async def ask_for_approval(run: Run, kind, repo, num, **extra):
    msg = run.msg
    r = await run.tools.call("request_approval", kind=kind, repo=repo, number=num, requested_by=msg.user,
                             channel_id=msg.channel_id, root_id=msg.thread_root, team=msg.team_name, **extra)
    return {**r, "approval_needed": True, "note": "Share the approval link; nothing happens until it is approved."}
