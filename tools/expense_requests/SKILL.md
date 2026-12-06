---
name: expense-requests
owner: finance-expenses
description: Expense questions and requests (conference tickets, travel, equipment, reimbursements, "can I expense…", "who approves…").
---
# Expense requests (owned by Finance · Expense Management)

1. Call `expense_requests_get_approval_route` with the amount (USD) and a category. It applies the Expense Policy and returns who has to approve, where to submit and the policy link. Never work out approvals yourself.
2. Answer in one or two sentences: who approves, where to submit, the receipt deadline, and the [Expense Policy](policy_url) link.
3. If pre-approval is needed, save a Finance Requests ticket draft with `create_ticket` (project `finance`; fill it from the thread: the amount, what it is for, and who asked), then offer it in a single question: "Should I open a Finance Requests ticket for this?"
4. If the policy doesn't cover the case (a currency other than USD, a gift, anything unusual), say so and offer to ask the finance team's channel instead (find it with `search_chat_channels`), showing the exact message first.
