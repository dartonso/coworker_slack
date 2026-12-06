"""Tools owned by Finance · Expense Management. Served by the coworker's MCP server as `expense_requests_<function>`.

Rules come from the Expense Policy in BookStack (company-policies/expense-policy). Change them here, in a PR the
owning team approves (see CODEOWNERS).
"""
from core import config

PRE_APPROVAL_OVER_USD = 2500
RECEIPT_DAYS = 30
TRAINING = {"conference", "training", "course", "certification"}


def get_approval_route(amount_usd: float, category: str = "") -> dict:
    """Who must approve an expense and where to submit it, per the Expense Policy. category: e.g. conference,
    travel, equipment, meal, software."""
    if amount_usd <= 0:
        raise ValueError("amount_usd must be positive")
    pre_approval = amount_usd > PRE_APPROVAL_OVER_USD
    training = category.strip().lower() in TRAINING
    return {
        "amount_usd": amount_usd,
        "counts_as": "training" if training else (category or "general"),
        "pre_approval_needed": pre_approval,
        "approvers": ["your manager", "Finance"] if pre_approval else [],
        "submit_to": "Redmine project Finance Requests (finance)" if training or pre_approval
                     else "the usual expense report",
        "receipts_within_days": RECEIPT_DAYS,
        "policy_url": f"{config.BOOKSTACK_URL}/books/company-policies/page/expense-policy",
    }


TOOLS = [get_approval_route]
