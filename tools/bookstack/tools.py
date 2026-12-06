"""MCP tools over BookStack: list books and write pages (create, append, replace; idempotent)."""
from core import store
from tools.bookstack import client as bookstack
from tools.registry import mcp_tool


@mcp_tool
def list_doc_books() -> dict:
    """BookStack books (slug, name) a new page can go in."""
    return {"books": [{"slug": b["slug"], "name": b["name"]} for b in bookstack.list_books()]}


@mcp_tool
def write_doc_page(action_key: str, mode: str, markdown: str, book: str = "", page: str = "", name: str = "",
                   actor: str = "") -> dict:
    """Write to BookStack. mode create: a new page `name` in `book` (slug). mode append: add a section at the end of
    `page` (link or id). mode replace: set the whole of `page` to `markdown`. Idempotent per action_key;
    BookStack keeps every revision, so a change can be rolled back there."""
    action = store.get_action(action_key)
    if action and action["state"] == "done":
        return {"url": action["result"], "changed": False}
    if mode == "create":
        if not (book and name):
            raise ValueError("create needs book (slug) and name")
        store.put_action(action_key, "doc", "creating", None, {"book": book, "name": name}, requested_by=actor or None)
        r = bookstack.create_page(book, name, markdown)
    else:
        if not page:
            raise ValueError(f"{mode} needs page (link or id)")
        store.put_action(action_key, "doc", "creating", None, {"page": page, "mode": mode}, requested_by=actor or None)
        r = bookstack.update_page(bookstack.page_id(page), markdown, mode, name)
    store.update_action(action_key, state="done", external_id=str(r["id"]), result=r["url"])
    return {"url": r["url"], "name": r["name"], "changed": True}
