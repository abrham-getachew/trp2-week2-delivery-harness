# Mold: halden-trail-refund-desk v2

## Request

Our holiday returns policy starts now. Orders delivered from November 15 to December 31 get 45 days for a full refund; other orders keep 30. Store credit for late returns gets a 10% bonus on the credit amount, after the label fee. And finance wants to see more of the refunds: the approval limit drops to $150. Everything else stays the same.

## Rules

Returns policy R1-R12 as in src/refund_desk/policy.py (policy_v2: holiday change).

## Decisions

- Decisions are plain code; a model only reads the customer's message. Reason: same facts give the same decision.
- Every money call has an idempotency key from ticket + action + line. Reason: duplicates never pay twice.
- DEFAULT (not confirmed): an approval that is rejected sends the ticket to a person.
- DEFAULT (not confirmed): for a late return the customer chooses credit or exchange; we wait for them.

## Answers from the client's people

- **client**: change order
  - "Our holiday returns policy starts now. Orders delivered from November 15 to December 31 get 45 days for a full refund; other orders keep 30. Store credit for late returns gets a 10% bonus on the credit amount, after the label fee. And finance wants to see more of the refunds: the approval limit drops to $150. Everything else stays the same."
