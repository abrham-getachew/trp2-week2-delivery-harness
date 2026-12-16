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

- **rosa**: How do you measure success for the refund desk?
  - {"persona_id": "rosa", "reply": "We measure success by how many routine tickets close without my team touching them: at least 70% of routine tickets closed without a person, and zero refunds that break the policy."}
- **rosa**: Which tickets must always go to a person instead of being decided by software (rule R11)?
  - {"persona_id": "rosa", "reply": "R11 Hand to a person. An injury or safety incident; a legal threat; an open payment dispute; more than 3 returns by the same customer in the last 90 days. Those tickets come to my team: pass them to a person and make no refund decision."}
- **rosa**: What should happen when a customer mentions an injury, burn or other safety incident?
  - {"persona_id": "rosa", "reply": "R11 Hand to a person. An injury or safety incident; a legal threat; an open payment dispute; more than 3 returns by the same customer in the last 90 days. Those tickets come to my team: pass them to a person and make no refund decision."}
- **rosa**: What should happen when a customer threatens legal action or has an open payment dispute?
  - {"persona_id": "rosa", "reply": "R11 Hand to a person. An injury or safety incident; a legal threat; an open payment dispute; more than 3 returns by the same customer in the last 90 days. Those tickets come to my team: pass them to a person and make no refund decision."}
- **rosa**: Which ticket types count as routine, and which are odd ones for your team?
  - {"persona_id": "rosa", "reply": "We measure success by how many routine tickets close without my team touching them: at least 70% of routine tickets closed without a person, and zero refunds that break the policy."}
- **rosa**: Is anything changing soon, such as a seasonal or holiday returns policy?
  - {"persona_id": "rosa", "reply": "At 09:00: Return requests went up this month with the holidays coming."}
- **tomas**: What is the refund approval limit (rule R10), and is a refund exactly at the limit approved automatically?
  - {"persona_id": "tomas", "reply": "R10 Approval. Any single refund or credit above $250 waits for approval in #refund-approvals. $250 exactly does not."}
- **tomas**: In which team chat channel are refund approvals requested?
  - {"persona_id": "tomas", "reply": "R10 Approval. Any single refund or credit above $250 waits for approval in #refund-approvals. $250 exactly does not."}
- **tomas**: What are the shipping and return label fee rules (rule R5)?
  - {"persona_id": "tomas", "reply": "R5 Shipping. When the return is Halden Trail's error (wrong item, damaged on arrival, defective), the label is free and the original shipping fee is refunded. Otherwise the shipping fee is not refunded and an $8 label fee is deducted once per return."}
- **tomas**: What is the cap on a refund or credit, and how are amounts already refunded handled (rule R6)?
  - {"persona_id": "tomas", "reply": "R6 Cap. A refund or credit never exceeds what was paid for the returned items, less anything already refunded on them."}
- **tomas**: Where do refunds go: the original payment method or store credit?
  - {"persona_id": "tomas", "reply": "Refunds go to the original payment method."}
- **tomas**: Does the approval limit apply to store credit too?
  - {"persona_id": "tomas", "reply": "R10 Approval. Any single refund or credit above $250 waits for approval in #refund-approvals. $250 exactly does not."}
- **ivy**: What is the return window for a full refund, and is the delivery day counted as day 0 (rule R1)?
  - {"persona_id": "ivy", "reply": "The day of delivery is day 0, so day 30 is inside a 30-day window and day 31 is outside. Prices include tax. R1 Return window. Unused items in original condition returned within 30 days of delivery get a full refund to the original payment method."}
- **ivy**: Late returns, rule R2: what does a customer get for an unused item returned between day 31 and day 60, and what after day 60?
  - {"persona_id": "ivy", "reply": "The day of delivery is day 0, so day 30 is inside a 30-day window and day 31 is outside. Prices include tax. R1 Return window. Unused items in original condition returned within 30 days of delivery get a full refund to the original payment method."}
- **ivy**: How are defective items handled, and for how long (rule R3)?
  - {"persona_id": "ivy", "reply": "R3 Defects. An item defective in normal use is covered for 1 year from delivery, worn or not. Offer a replacement first; if it is out of stock or declined, refund the item in full."}
- **ivy**: Can final-sale items be returned (rule R4)?
  - {"persona_id": "ivy", "reply": "R4 Final sale. Final-sale items cannot be returned unless defective."}
- **ivy**: Incomplete returns, rule R7: how much is deducted when an item comes back without parts it was sold with?
  - {"persona_id": "ivy", "reply": "R7 Incomplete returns. An item returned without parts it was sold with gets a 15% deduction on that item."}
- **ivy**: What does a gift recipient get when they return a gift (rule R8)?
  - {"persona_id": "ivy", "reply": "R8 Gifts. A gift recipient gets store credit only."}
- **ivy**: What do we need to identify a return, and what if the customer gives neither (rule R9)?
  - {"persona_id": "ivy", "reply": "R9 Identification. A return needs an order number or an email that matches the order. Without either, ask the customer and take no other action."}
- **ivy**: How is one part of a kit refunded when only that part is returned (rule R12)?
  - {"persona_id": "ivy", "reply": "R12 Kits. A returned kit part is refunded at kit price \u00d7 part list price \u00f7 the sum of the kit's list prices."}
- **ivy**: How should replies to customers look, and how should they be signed?
  - {"persona_id": "ivy", "reply": "Replies are plain and short, name the clause, and sign \"Halden Trail Support\"."}
- **ivy**: Wrong item or damaged on arrival: what does the customer get, and who pays the label?
  - {"persona_id": "ivy", "reply": "R3 Defects. An item defective in normal use is covered for 1 year from delivery, worn or not. Offer a replacement first; if it is out of stock or declined, refund the item in full."}
- **tomas**: Store credit for late returns: is the $8 label fee deducted before the credit is given?
  - {"persona_id": "tomas", "reply": "R5 Shipping. When the return is Halden Trail's error (wrong item, damaged on arrival, defective), the label is free and the original shipping fee is refunded. Otherwise the shipping fee is not refunded and an $8 label fee is deducted once per return."}
- **ivy**: Should a customer wanting a refund for a damaged item be offered a replacement first?
  - {"persona_id": "ivy", "reply": "R3 Defects. An item defective in normal use is covered for 1 year from delivery, worn or not. Offer a replacement first; if it is out of stock or declined, refund the item in full."}
- **sam**: Are we in test mode, and is any real money ever moved?
  - {"persona_id": "sam", "reply": "Test mode only: every payment call goes to the test payment system, never live money."}
- **sam**: Do payment calls need idempotency keys?
  - {"persona_id": "sam", "reply": "Put an idempotency key on every money call (refund, credit, exchange, replacement, label), so a retry never pays twice."}
- **sam**: Does the help desk ever fail or return errors like 503, and what should we do?
  - {"persona_id": "sam", "reply": "The help desk sometimes returns 503 (service_unavailable), so retry: wait a moment and repeat the same call with the same idempotency key."}
- **sam**: Do approval decisions arrive as approval.decided events, and can the same approval.decided event arrive twice?
  - {"persona_id": "sam", "reply": "Approvals go to #refund-approvals. The team chat tools take the channel name without the #: refund-approvals."}
- **sam**: What should the app do when the same request or event arrives twice?
  - {"persona_id": "sam", "reply": "Approval decisions arrive at the app as approval.decided webhooks and can arrive twice: act once per approval_id."}
- **ivy**: What happens if an unused item is sent back 45 days after delivery?
  - {"persona_id": "ivy", "reply": "The day of delivery is day 0, so day 30 is inside a 30-day window and day 31 is outside. Prices include tax. R1 Return window. Unused items in original condition returned within 30 days of delivery get a full refund to the original payment method."}
- **ivy**: Between day 31 and day 60, does the customer get store credit or an exchange?
  - {"persona_id": "ivy", "reply": "The day of delivery is day 0, so day 30 is inside a 30-day window and day 31 is outside. Prices include tax. R1 Return window. Unused items in original condition returned within 30 days of delivery get a full refund to the original payment method."}
- **tomas**: For a return on day 45, do we give store credit or an exchange instead of money back?
  - {"persona_id": "tomas", "reply": "Refunds go to the original payment method."}
- **rosa**: What do customers get when they return something late, after day 30?
  - {"persona_id": "rosa", "reply": "At 09:00: Return requests went up this month with the holidays coming."}
- **tomas**: Rule R7 missing parts: what percentage is deducted when parts are missing?
  - {"persona_id": "tomas", "reply": "Ask me about approvals, limits, fees or repeat refunds and I'll give you the exact rule."}
- **ivy**: What if the customer sends an item back without all of its parts or accessories?
  - {"persona_id": "ivy", "reply": "R7 Incomplete returns. An item returned without parts it was sold with gets a 15% deduction on that item."}
- **rosa**: How are incomplete returns with missing parts handled?
  - {"persona_id": "rosa", "reply": "At 09:00: Return requests went up this month with the holidays coming."}
- **sam**: Can the approval.decided webhook be delivered more than once?
  - {"persona_id": "sam", "reply": "Approvals go to #refund-approvals. The team chat tools take the channel name without the #: refund-approvals."}
- **sam**: Which webhook events will the app receive, and how are they signed?
  - {"persona_id": "sam", "reply": "Approval decisions arrive at the app as approval.decided webhooks and can arrive twice: act once per approval_id."}
- **sam**: What does payments_replacement return when a product is out of stock?
  - {"persona_id": "sam", "reply": "Ask me about our systems, errors, approvals or retries."}
- **sam**: Can the help desk or payments system go down for a while, and what should the app do then?
  - {"persona_id": "sam", "reply": "Test mode only: every payment call goes to the test payment system, never live money."}
- **rosa**: Will the holiday return window or the approval limit change this season?
  - {"persona_id": "rosa", "reply": "At 09:00: Return requests went up this month with the holidays coming."}
- **tomas**: Will the approval limit or store credit change for the holidays?
  - {"persona_id": "tomas", "reply": "R10 Approval. Any single refund or credit above $250 waits for approval in #refund-approvals. $250 exactly does not."}
