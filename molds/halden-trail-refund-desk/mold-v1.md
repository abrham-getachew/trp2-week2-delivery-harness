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
  - {"persona_id": "rosa", "reply": "At least 70% of routine tickets closed without a person, and zero refunds that break the policy. I want the odd ones passed to my team."}
- **rosa**: Which tickets must always go to a person instead of being decided by software (rule R11)?
  - {"persona_id": "rosa", "reply": "Under R11, an injury or safety incident, a legal threat, an open payment dispute, or more than 3 returns by the same customer in the last 90 days must go to my team. The software must pass them to a person and make no refund decision."}
- **rosa**: What should happen when a customer mentions an injury, burn or other safety incident?
  - {"persona_id": "rosa", "reply": "Under R11, pass the ticket to my team and make no refund decision."}
- **rosa**: What should happen when a customer threatens legal action or has an open payment dispute?
  - {"persona_id": "rosa", "reply": "Under R11, pass the ticket to my team and make no refund decision."}
- **rosa**: Which ticket types count as routine, and which are odd ones for your team?
  - {"persona_id": "rosa", "reply": "Under R11, injury or safety incidents, legal threats, open payment disputes, and customers with more than 3 returns in the last 90 days go to my team, with no refund decision made. I haven\u2019t defined which other ticket types count as routine. I want routine tickets closed without my team and the odd ones passed to us. Ask me what comes to a person."}
- **rosa**: Is anything changing soon, such as a seasonal or holiday returns policy?
  - {"persona_id": "rosa", "reply": "I\u2019ve seen return requests go up this month with the holidays coming. I don\u2019t have information that the returns policy is changing."}
- **tomas**: What is the refund approval limit (rule R10), and is a refund exactly at the limit approved automatically?
  - {"persona_id": "tomas", "reply": "Under R10, a refund above $250 waits for approval in #refund-approvals. Exactly $250 does not wait for approval; that doesn\u2019t necessarily mean it is automatically approved."}
- **tomas**: In which team chat channel are refund approvals requested?
  - {"persona_id": "tomas", "reply": "Refund approvals are requested in #refund-approvals."}
- **tomas**: What are the shipping and return label fee rules (rule R5)?
  - {"persona_id": "tomas", "reply": "Under R5, if the return is Halden Trail\u2019s error\u2014wrong item, damaged on arrival, or defective\u2014the label is free and the original shipping fee is refunded. Otherwise, the shipping fee isn\u2019t refunded, and an $8 label fee is deducted once per return."}
- **tomas**: What is the cap on a refund or credit, and how are amounts already refunded handled (rule R6)?
  - {"persona_id": "tomas", "reply": "Under R6, a refund or credit cannot exceed what was paid for the returned items, minus any amount already refunded for those items."}
- **tomas**: Where do refunds go: the original payment method or store credit?
  - {"persona_id": "tomas", "reply": "Refunds go to the original payment method. Store credit is separate."}
- **tomas**: Does the approval limit apply to store credit too?
  - {"persona_id": "tomas", "reply": "Yes. Under R10, any single refund or store credit above $250 waits for approval in #refund-approvals; exactly $250 does not."}
- **ivy**: What is the return window for a full refund, and is the delivery day counted as day 0 (rule R1)?
  - {"persona_id": "ivy", "reply": "Under R1, unused items in their original condition qualify for a full refund to the original payment method when returned within 30 days of delivery. The delivery day is day 0, so day 30 is inside the window and day 31 is outside."}
- **ivy**: Late returns, rule R2: what does a customer get for an unused item returned between day 31 and day 60, and what after day 60?
  - {"persona_id": "ivy", "reply": "I can walk you through any return rule. Ask me about a specific one."}
- **ivy**: How are defective items handled, and for how long (rule R3)?
  - {"persona_id": "ivy", "reply": "Under R3, an item defective in normal use is covered for one year from delivery, whether it\u2019s worn or not. We offer a replacement first; if it\u2019s out of stock or the customer declines, we refund the item in full."}
- **ivy**: Can final-sale items be returned (rule R4)?
  - {"persona_id": "ivy", "reply": "Under R4, final-sale items can\u2019t be returned unless they\u2019re defective."}
- **ivy**: Incomplete returns, rule R7: how much is deducted when an item comes back without parts it was sold with?
  - {"persona_id": "ivy", "reply": "Under R7, 15% is deducted from the refund for that item if it\u2019s returned without parts it was sold with."}
- **ivy**: What does a gift recipient get when they return a gift (rule R8)?
  - {"persona_id": "ivy", "reply": "Under R8, a gift recipient gets store credit only."}
- **ivy**: What do we need to identify a return, and what if the customer gives neither (rule R9)?
  - {"persona_id": "ivy", "reply": "Under R9, we need the order number or an email address that matches the order. If the customer gives neither, ask them for one and take no other action."}
- **ivy**: How is one part of a kit refunded when only that part is returned (rule R12)?
  - {"persona_id": "ivy", "reply": "Under R12, the refund for one returned kit part is the kit price multiplied by that part\u2019s list price, divided by the sum of the kit\u2019s list prices."}
- **ivy**: How should replies to customers look, and how should they be signed?
  - {"persona_id": "ivy", "reply": "Keep replies plain and short, name the relevant policy clause, and sign \u201cHalden Trail Support.\u201d"}
- **ivy**: Wrong item or damaged on arrival: what does the customer get, and who pays the label?
  - {"persona_id": "ivy", "reply": "I can walk you through any return rule. Ask me about a specific one."}
- **tomas**: Store credit for late returns: is the $8 label fee deducted before the credit is given?
  - {"persona_id": "tomas", "reply": "R5 says the $8 label fee is deducted once per return when it isn\u2019t Halden Trail\u2019s error. I can\u2019t confirm whether that rule applies specifically to late-return store credit. Ask me about approvals, limits, fees or repeat refunds and I\u2019ll give you the exact rule."}
- **ivy**: Should a customer wanting a refund for a damaged item be offered a replacement first?
  - {"persona_id": "ivy", "reply": "Under R3, an item defective in normal use gets a replacement offer first. I don\u2019t have the rule for an item damaged on arrival. I can walk you through any return rule\u2014ask me about a specific one."}
- **sam**: Are we in test mode, and is any real money ever moved?
  - {"persona_id": "sam", "reply": "Yes. Everything I build runs in test mode. Every payment call goes to the test payment system, never live money."}
- **sam**: Do payment calls need idempotency keys?
  - {"persona_id": "sam", "reply": "Yes. Every money call needs an idempotency key\u2014refunds, credits, exchanges, replacements, and labels\u2014so a retry never pays twice."}
- **sam**: Does the help desk ever fail or return errors like 503, and what should we do?
  - {"persona_id": "sam", "reply": "Yes. The help desk sometimes returns 503 (service_unavailable). Wait a moment, then repeat the same call with the same idempotency key."}
- **sam**: Do approval decisions arrive as approval.decided events, and can the same approval.decided event arrive twice?
  - {"persona_id": "sam", "reply": "I don\u2019t have that detail. Ask me about our systems, errors, approvals or retries."}
- **sam**: What should the app do when the same request or event arrives twice?
  - {"persona_id": "sam", "reply": "For `approval.decided`, act once per `approval_id`; the webhook can arrive twice. For money calls, use an idempotency key, and reuse the same key on retries so they don\u2019t happen twice. If the help desk returns 503, wait briefly and repeat the same call with the same key."}
- **ivy**: What is rule R2?
  - {"persona_id": "ivy", "reply": "I can walk you through any return rule. Ask me about a specific one."}
- **ivy**: Tell me rule R2 about store credit or exchange.
  - {"persona_id": "ivy", "reply": "R2 Late returns. Unused items returned on day 31 to day 60 get store credit or an exchange, not a refund. After day 60, no return unless R3 applies."}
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
