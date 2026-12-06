"""Orchestrator tools for docs. Host rule: a page is only written after the person said yes."""
import hashlib

from core import config
from main_agent.context import S, Run, draft_or_confirmed, draft_saved, obj

TOOLS = [
    {"name": "list_doc_books", "description": "BookStack books (slug, name) a new doc page can go in.",
     "input_schema": obj({})},
    {"name": "write_doc_page", "description": "Write to the docs (BookStack). mode 'create': a new page `name` in "
     "`book` (slug from list_doc_books). mode 'append': add a section at the end of `page` (link or id). mode "
     "'replace': the whole new text of `page` (read_link it first and keep everything that should stay). Markdown. "
     "The first call only saves a draft (nothing is written): say what you will write and where, and ask. After "
     "the person's yes, call it again and the saved draft is written exactly as shown.",
     "input_schema": obj({"mode": {"type": "string", "enum": ["create", "append", "replace"]}, "markdown": S,
                          "book": S, "page": S, "name": S}, ["mode", "markdown"])},
]


async def list_doc_books(run: Run):
    return await run.tools.call("list_doc_books")


async def write_doc_page(run: Run, mode, markdown, book="", page="", name=""):
    msg = run.msg
    fields = {"mode": mode, "markdown": markdown, "book": book, "page": page, "name": name}
    args = draft_or_confirmed(run, "write_doc_page", fields)
    if args is None:
        return draft_saved("write_doc_page", fields)
    mode, markdown, book, page, name = (args[k] for k in ("mode", "markdown", "book", "page", "name"))
    text = markdown.strip()
    if mode != "replace":   # a new page or section says who asked for it; a full rewrite stays clean
        text += f"\n\n_Written by @{config.MATTERMOST_BOT_USERNAME} for @{msg.user}: [discussion]({msg.link()})_"
    seed = f"{mode}{book}{page}{name}{markdown}"
    key = f"doc:{msg.thread_root}:{hashlib.sha1(seed.encode()).hexdigest()[:8]}"
    return await run.tools.call("write_doc_page", action_key=key, mode=mode, markdown=text, book=book, page=page,
                                name=name, actor=msg.user)
