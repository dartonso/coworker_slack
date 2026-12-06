"""Orchestrator tool for data questions: the model picks the question, code does the maths."""
from main_agent.context import S, Run, obj

TOOLS = [
    {"name": "create_data_report", "description": "Count records and publish an HTML report in Mission Control; "
     "returns the report link and the top numbers. dataset: tickets (all Redmine issues; group by project, tracker, "
     "status, priority, month, topic, customer), prs (all Gitea PRs; repo, state, author, month, topic), chat "
     "(messages matching `contains`; channel, user, month, topic). `topic` merges per-customer/per-service variants "
     "of the same subject. `contains` keeps rows whose text has all those words; filter_field/filter_value keep one "
     "value.",
     "input_schema": obj({"dataset": {"type": "string", "enum": ["tickets", "prs", "chat"]}, "group_by": S,
                          "title": S, "question": S, "contains": S, "filter_field": S, "filter_value": S},
                         ["dataset", "group_by", "title"])},
]


async def create_data_report(run: Run, **args):
    return await run.tools.call("create_data_report", **{k: v for k, v in args.items() if v not in (None, "")},
                                requested_by=run.msg.user, thread_url=run.msg.link())
