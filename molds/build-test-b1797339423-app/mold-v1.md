# Mold v1: Halden Trail Support Return and Refund Automation

Automates customer return and refund processing for outdoor gear online purchases, evaluating eligibility, calculating credits/refunds, requesting team approval for high-value refunds, asking for missing details, and escalating complex or sensitive cases to human support.

## Rules

- **R1** Unused items returned within 30 days of delivery (delivery day is day 0) get a full refund.  
  _source: ivy_
- **R2** Unused items returned on day 31-60 get store credit or an exchange, not a refund; after day 60 no return is accepted unless covered by R3.  
  _source: ivy_
- **R3** Defects are covered for 1 year from delivery, whether worn or not. Offer a replacement first; if out of stock or declined, issue a refund in full.  
  _source: ivy_
- **R4** Final sale items cannot be returned unless defective.  
  _source: ivy_
- **R5** When the return is our error (wrong item, damaged on arrival, defective), the label is free and the original shipping fee is refunded; otherwise the shipping fee is not refunded and an $8 label fee is deducted once per return.  
  _source: tomas_
- **R6** A refund or credit never exceeds what was paid for the returned items, less anything already refunded.  
  _source: tomas_
- **R7** Missing parts result in a 15% deduction on that item.  
  _source: ivy_
- **R8** A gift recipient gets store credit only.  
  _source: ivy_
- **R9** Must have an order number or an email matching the order; if missing, ask the customer for details and do nothing else.  
  _source: ivy_
- **R10** Any single refund or credit above $250 (25000 cents) waits for approval in #refund-approvals; exactly $250 does not. Refunds go to the original payment method. All monetary amounts are handled in cents.  
  _source: tomas_
- **R11** Hand to a person any ticket involving an injury or safety incident, any legal threat, an open payment dispute, or a customer with more than 3 returns in the last 90 days.  
  _source: rosa_
- **R12** A kit part is refunded at: kit price x part list price / sum of the kit's list prices.  
  _source: ivy_
- **R13** Customer automated replies must be plain and short, explicitly name the policy clause (e.g., R1, R3), and sign off with 'Halden Trail Support'.  
  _source: ivy_
- **R14** Use idempotency keys on every monetary API call. Retry on HTTP 503 errors from the help desk. Handle duplicate approval.decided events gracefully.  
  _source: sam_

## Deliveries

- `ticket.created`: 1. Call helpdesk_get_ticket with retry on 503.
2. Extract read_fields (order_id, email, issue category, item condition, missing parts, safety/legal/dispute flags).
3. Check R9: if order cannot be identified by order number or matching email (via payments_find_orders), reply asking for order details citing R9, sign 'Halden Trail Support', and stop.
4. Check R11: check customer return history via helpdesk_customer_returns(90, customer). If customer has >3 returns in 90 days, or if there is an injury/safety incident, legal threat, or open payment dispute, assign/hand off ticket to human support via helpdesk_set_ticket_status and stop.
5. Retrieve order details via payments_get_order.
6. Evaluate policy (R1-R4, R7, R8, R12) to calculate refund/credit/exchange amount in cents, applying shipping/label logic (R5) and capping (R6).
7. Check R10 threshold: if refund/credit > $250 (>25000 cents), call teamchat_request_approval to channel '#refund-approvals' and set ticket status to deferred/pending approval.
8. If <= $250 (<=25000 cents), execute payments call (payments_refund_line, payments_credit_line, or payments_replacement) with idempotency key.
9. Send customer reply via helpdesk_reply citing policy clause and signed 'Halden Trail Support'. Set ticket status to handled.
- `approval.decided`: 1. Verify if approval was already processed (idempotency check).
2. If decision is approved: execute payments_refund_line or payments_credit_line using idempotency key. Send customer reply via helpdesk_reply citing policy clause R10 and sign 'Halden Trail Support'. Update ticket status to handled.
3. If decision is rejected: post internal note via helpdesk_note, inform customer or escalate ticket to human agent via helpdesk_set_ticket_status.

## Reading fields (the only things a model reads)

- `order_id`: string - Order identification number parsed from ticket
- `customer_email`: string - Customer email address
- `return_reason`: string - Reason for return (defective, wrong item, damaged, changed mind, fit issue)
- `item_condition`: string - Unused, worn, defective, or missing parts
- `missing_parts`: boolean - True if return is missing components/parts
- `is_gift`: boolean - True if customer is a gift recipient
- `safety_incident`: boolean - True if ticket mentions injury or safety hazard
- `legal_threat`: boolean - True if ticket mentions legal action or lawyer
- `payment_dispute`: boolean - True if ticket mentions chargeback or payment dispute

## Decisions

- Use idempotency keys on all monetary and ticket action API calls — _reason: Prevents double-refunding or duplicate actions when receiving duplicate webhooks or approval.decided events._
- Automatic retry mechanism for helpdesk API — _reason: Sam noted the help desk occasionally returns HTTP 503 errors._
- Immediate escalation on R11 risk triggers — _reason: Safety incidents, legal threats, payment disputes, and high-frequency returners require human discretion to mitigate risk._

## Success

At least 70% of routine tickets closed without a person, and zero policy breaches.
