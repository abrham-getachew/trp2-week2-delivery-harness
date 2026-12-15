# Mold v1: Halden Trail Automated Return & Refund System

Automated return and refund processing software for outdoor gear e-commerce. Evaluates return requests against policy rules, handles refunds, store credits, exchanges, missing details requests, and team chat approvals for high-value refunds while escalating complex or risky cases to human agents.

## Rules

- **R1** Unused items returned within 30 days of delivery (delivery day is day 0) get a full refund.  
  _source: ivy_
- **R2** Unused items returned on day 31-60 get store credit or an exchange, not a refund; after day 60 no return unless R3 applies.  
  _source: ivy_
- **R3** Defects are covered for 1 year, worn or not; offer a replacement first, and if out of stock or declined, issue a refund in full.  
  _source: ivy_
- **R4** Final sale items cannot be returned unless defective.  
  _source: ivy_
- **R5** When the return is due to company error (wrong item, damaged on arrival, defective), the return label is free and the original shipping fee is refunded; otherwise original shipping is not refunded and an $8 label fee is deducted once per return.  
  _source: tomas_
- **R6** A refund or credit never exceeds what was paid for the returned items, less anything already refunded.  
  _source: tomas_
- **R7** If parts are missing from a returned item, apply a 15% deduction on that item.  
  _source: ivy_
- **R8** A gift recipient gets store credit only.  
  _source: ivy_
- **R9** An order number or an email matching the order is required; if missing, ask the customer for details and do nothing else.  
  _source: ivy_
- **R10** Any single refund or credit above $250 (25000 cents) waits for approval in #refund-approvals; exactly $250 does not. Refunds go to the original payment method. All financial amounts are processed in cents.  
  _source: tomas_
- **R11** Hand to a person any request involving an injury or safety incident, any legal threat, an open payment dispute, or a customer with more than 3 returns in the last 90 days.  
  _source: rosa_
- **R12** A kit part is refunded at: kit price x part list price / sum of the kit's list prices. Customer replies must be plain and short, name the policy clause, and be signed 'Halden Trail Support'.  
  _source: ivy_
- **R13** Operate in test mode only. Pass idempotency keys on every monetary transaction call. Approvals are requested in #refund-approvals via teamchat_request_approval and resolved via approval.decided events (which may arrive duplicate). Retry help desk API calls on 503 errors.  
  _source: sam_

## Deliveries

- `ticket.created`: 1. Retrieve ticket content using helpdesk_get_ticket (retry on 503 errors).
2. Read key fields from ticket content (order_id, customer_email, reason, item condition, missing info, safety/legal flags).
3. Apply R9: Check for order_id or matching email via payments_find_orders. If missing, reply to customer asking for order details using helpdesk_reply, signed 'Halden Trail Support', and stop.
4. Fetch order details using payments_get_order.
5. Apply R11: Check customer return history via helpdesk_customer_returns(90 days). If > 3 returns, or if safety incident, legal threat, or payment dispute is present, hand off ticket to a human agent using helpdesk_set_ticket_status.
6. Evaluate return eligibility using R1, R2, R3, R4, R7, R8, R12 and shipping/label adjustments per R5 and caps per R6.
7. Check R10 financial approval limit: If calculated refund or credit exceeds $250 (25000 cents), send approval request to #refund-approvals using teamchat_request_approval with an idempotency key and set ticket status to pending approval.
8. If amount <= $250, execute action immediately: issue refund via payments_refund_line or store credit via payments_credit_line or replacement via payments_replacement, generate label via payments_label, reply to customer citing exact policy clause signed 'Halden Trail Support', and update ticket status using helpdesk_set_ticket_status.
- `approval.decided`: 1. Check idempotency to ensure this approval decision event has not already been processed.
2. If decision is 'approved', execute the approved payment refund (payments_refund_line) or credit (payments_credit_line), generate label (payments_label), send reply to customer via helpdesk_reply citing policy clause and signed 'Halden Trail Support', and set ticket status to closed via helpdesk_set_ticket_status.
3. If decision is 'rejected', notify customer or hand ticket to team via helpdesk_set_ticket_status.

## Reading fields (the only things a model reads)

- `order_id`: string - The order identifier provided in the ticket or request.
- `customer_email`: string - Email address of the customer making the request.
- `reason_for_return`: string - Stated reason (defective, wrong item, damaged on arrival, changed mind, etc.).
- `item_condition`: string - Condition of the returned item (unused, worn, missing parts).
- `days_since_delivery`: integer - Days elapsed between delivery date (day 0) and return request date.
- `is_gift_recipient`: boolean - True if the person requesting return is a gift recipient.
- `safety_or_legal_flag`: boolean - True if ticket indicates injury/safety incident, legal threat, or payment dispute.
- `requested_action`: string - Customer choice of refund, store credit, or replacement/exchange.

## Decisions

- Enforce strict monetary threshold of $250.00 (25000 cents) for chat approval. — _reason: Tomas explicitly defined that amounts strictly over $250 require approval in #refund-approvals, while amounts of exactly $250 do not._
- Require idempotency keys on all financial transaction tool calls. — _reason: Sam specified test mode execution and mandatory idempotency keys on every money call to avoid duplicate charges/credits._
- Automatically prompt customer and pause processing when order identification is missing. — _reason: Ivy specified under R9 that if order number or matching email is missing, ask customer and do nothing else._

## Success

Success means at least 70% of routine tickets closed without a person, and zero policy breaches.
