"""A tiny fake Larkspur Pantry world for testing the discovery run. Port 9010, path /mcp."""
import uvicorn
from mcp.server.fastmcp import FastMCP
from mcp.server.transport_security import TransportSecuritySettings

w = FastMCP("fake-larkspur", stateless_http=True, json_response=True,
            transport_security=TransportSecuritySettings(enable_dns_rebinding_protection=False))
CALLS = []


def ok(tool, data):
    CALLS.append(tool)
    return {"ok": True, "data": {"status": 200, "replayed": False, "response": data, "tool": tool}, "error": None}


@w.tool()
def view() -> dict:
    return ok("view", {"brief": "Larkspur box desk", "people": [
        {"persona_id": "roisin", "name": "Róisín", "role": "Customer care lead", "suggested_questions": ["What do you need?"]},
        {"persona_id": "declan", "name": "Declan", "role": "Kitchen operations"},
        {"persona_id": "aoife", "name": "Aoife", "role": "Accounts"},
        {"persona_id": "tomas", "name": "Tomás", "role": "Account manager"}]})


@w.tool()
def ask_person(persona_id: str, question: str) -> dict:
    return ok("ask_person", {"answer": f"{persona_id} answers: {question[:40]}"})


@w.tool()
def policy_list_pages() -> dict:
    return ok("policy_list_pages", {"pages": [{"page_id": "PG-101", "title": "Skips"}]})


@w.tool()
def policy_get_page(page_id: str) -> dict:
    return ok("policy_get_page", {"page_id": page_id, "text": "Skips before the cutoff are free."})


@w.tool()
def helpdesk_list_tickets() -> dict:
    return ok("helpdesk_list_tickets", {"tickets": [{"ticket_id": "TK-201", "order_id": "LP-3001"}]})


@w.tool()
def helpdesk_get_ticket(ticket_id: str) -> dict:
    return ok("helpdesk_get_ticket", {"ticket": {"id": ticket_id}, "text": "Please skip next week, order LP-3001."})


@w.tool()
def helpdesk_note(ticket_id: str, text: str, idempotency_key: str = "") -> dict:
    return ok("helpdesk_note", {"noted": True})


@w.tool()
def helpdesk_set_status(ticket_id: str, status: str, idempotency_key: str = "") -> dict:
    return ok("helpdesk_set_status", {"status": status})


@w.tool()
def orders_get(order_id: str) -> dict:
    return ok("orders_get", {"order": {"id": order_id, "delivery_day": "Tuesday"}})


@w.tool()
def kitchen_get_schedule() -> dict:
    return ok("kitchen_get_schedule", {"cutoffs": {"Tuesday": "Sunday 23:59"}})


@w.tool()
def payments_refund(order_id: str, amount: int, idempotency_key: str) -> dict:
    return ok("payments_refund", {"refunded": amount})


@w.tool()
def mark_build_complete(order_id: str, release: dict) -> dict:
    return ok("mark_build_complete", {"accepted": True})


@w.tool()
def report_change_live(order_id: str, version: str, commit_sha: str) -> dict:
    return ok("report_change_live", {"accepted": True})


@w.tool()
def calls() -> dict:
    return {"calls": CALLS}


if __name__ == "__main__":
    uvicorn.run(w.streamable_http_app(), host="127.0.0.1", port=9010, log_level="warning")
