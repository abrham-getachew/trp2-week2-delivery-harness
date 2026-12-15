# Mold: halden-trail-refund-desk v1

## Request

We sell outdoor gear online and get about 400 return and refund requests a week. We want software that reads each request, checks the order, applies our returns policy, refunds or offers credit or an exchange, asks the customer when something is missing, and passes the odd ones to my team. Any refund over our approval limit needs one of us to approve it in our team chat first. Every decision should say which part of the policy it rests on. We measure success by how many routine tickets close without my team touching them, with zero refunds that break the policy.

## Rules

Returns policy R1-R12 as in src/refund_desk/policy.py (POLICY_V1).

## Decisions

- Decisions are plain code; a model only reads the customer's message. Reason: same facts give the same decision.
- Every money call has an idempotency key from ticket + action + line. Reason: duplicates never pay twice.
- DEFAULT (not confirmed): an approval that is rejected sends the ticket to a person.
- DEFAULT (not confirmed): for a late return the customer chooses credit or exchange; we wait for them.

## Answers from the client's people

- **rosa**: How do you measure success, and which tickets must always go to a person?
  - {"ok": true, "data": {"persona_id": "rosa", "reply": "We measure success by how many routine tickets close without my team touching them: at least 70% of routine tickets closed without a person, and zero refunds that break the policy."}, "error": null, "grade": null}
- **rosa**: Is there anything about returns that the written request does not say?
  - {"ok": true, "data": {"persona_id": "rosa", "reply": "At 09:00: Return requests went up this month with the holidays coming."}, "error": null, "grade": null}
- **tomas**: What is the approval limit, and are there any fees on returns?
  - {"ok": true, "data": {"persona_id": "tomas", "reply": "R5 Shipping. When the return is Halden Trail's error (wrong item, damaged on arrival, defective), the label is free and the original shipping fee is refunded. Otherwise the shipping fee is not refunded and an $8 label fee is deducted once per return."}, "error": null, "grade": null}
- **tomas**: How should repeat refunds and amounts already refunded be handled? Where do refunds go?
  - {"ok": true, "data": {"persona_id": "tomas", "reply": "R6 Cap. A refund or credit never exceeds what was paid for the returned items, less anything already refunded on them."}, "error": null, "grade": null}
- **ivy**: Please list each return rule we must apply, with its number.
  - {"ok": true, "data": {"persona_id": "ivy", "reply": "At 09:00: Customers ask about gifts and late returns most at this time of year."}, "error": null, "grade": null}
- **ivy**: How should replies to customers look, and how should they be signed?
  - {"ok": true, "data": {"persona_id": "ivy", "reply": "Replies are plain and short, name the clause, and sign \"Halden Trail Support\"."}, "error": null, "grade": null}
- **sam**: Which systems do we use, how do approvals work, and how should we handle errors and retries?
  - {"ok": true, "data": {"persona_id": "sam", "reply": "Test mode only: every payment call goes to the test payment system, never live money."}, "error": null, "grade": null}
- **sam**: Can approval decisions or other events arrive twice? Any test-mode rules?
  - {"ok": true, "data": {"persona_id": "sam", "reply": "Test mode only: every payment call goes to the test payment system, never live money."}, "error": null, "grade": null}
