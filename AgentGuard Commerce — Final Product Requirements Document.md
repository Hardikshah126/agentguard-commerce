# AgentGuard Commerce

## Razorpay AI Buildathon — Track 01: AI Growth & Agentic Commerce

**Version:** 2.0  
**Status:** Final Build PRD  
**Build Window:** 13 days  
**Product:** AgentGuard Commerce  
**Track:** 01 — AI Growth & Agentic Commerce

### Core Thesis

> **AI can sell. AI cannot authorize itself.**

AgentGuard Commerce is an AI-powered shopping and checkout system that allows a customer to shop conversationally while a deterministic financial control layer, **AgentGuard**, governs every AI-initiated money action before it reaches Razorpay.

The system combines:

```text
AI Commerce Agent
        +
Merchant Catalog
        +
Revenue-oriented Recommendations
        +
AgentGuard Financial Control Plane
        +
Razorpay Test Mode
        +
Audit Trail
```

The AI handles ambiguity:

```text
Understand intent
Search products
Recommend products
Upsell
Manage conversation
Build cart
```

Deterministic infrastructure handles correctness:

```text
Price
Cart total
Customer confirmation
Permissions
Spending limits
Merchant policy
Cart integrity
Idempotency
Payment state
```

Razorpay handles payment execution.

---

# 1. Executive Summary

Traditional ecommerce is designed around humans manually browsing websites, searching products, comparing options, adding items to carts and navigating checkout.

AgentGuard Commerce demonstrates a different model:

A customer can simply say:

> "I need running shoes under ₹5,000 for daily training. I don't want black."

The AI agent:

1. Understands the customer's requirements.
2. Searches the merchant's structured catalog.
3. Displays real products with images, prices, colors and attributes.
4. Recommends suitable products.
5. Responds to customer preferences.
6. Suggests relevant complementary products.
7. Builds the cart.
8. Presents the final cart to the customer.
9. Waits for explicit customer confirmation.

When the customer says:

> "Buy it."

the AI does **not** directly execute payment.

Instead:

```text
AI Payment Request
        ↓
AgentGuard
        ↓
Validate
        ↓
ALLOW / REVIEW / BLOCK
        ↓
Razorpay Test Mode
```

AgentGuard verifies:

- Agent identity
- Agent permissions
- Customer consent
- Cart integrity
- Final amount
- Merchant transaction limits
- Merchant policies
- Duplicate/idempotency state
- Payment state

Only a valid request reaches Razorpay.

The demo intentionally introduces an invalid payment request:

```text
Customer-approved amount: ₹5,098
AI-requested amount:      ₹50,980
```

AgentGuard detects the mismatch and blocks the request **before Razorpay is called**.

The system then recovers by recalculating the correct cart amount, requesting fresh confirmation and successfully processing the valid transaction.

---

# 2. Buildathon Alignment

## Razorpay Track

**Track 01 — AI Growth & Agentic Commerce**

The project directly addresses both objectives:

### Grow merchant revenue

The AI:

- Reduces product discovery friction.
- Recommends products.
- Performs contextual upselling/cross-selling.
- Reduces checkout friction.
- Measures AOV and conversion outcomes.

### Make merchants sellable to AI buyers

The merchant exposes a structured, machine-readable catalog that an AI agent can:

```text
Discover
→ Understand
→ Recommend
→ Select
→ Cart
→ Checkout
→ Transact
```

The architecture also directly addresses the track requirement that money actions be:

```text
Bounded
Explainable
Gated
Auditable
```

---

# 3. Problem Statement

Current ecommerce assumes the customer is the interface.

The customer must:

```text
Open website
→ Search
→ Filter
→ Compare
→ Select
→ Add to cart
→ Checkout
→ Pay
```

AI enables a conversational alternative:

```text
Customer intent
→ AI shopping agent
→ Product discovery
→ Recommendation
→ Cart
→ Checkout
```

However, autonomous commerce introduces a critical question:

> **What happens when an AI agent that can shop can also initiate financial actions?**

An LLM is probabilistic.

Payment authorization requires deterministic correctness.

AgentGuard addresses this gap.

---

# 4. Product Vision

Build a trustworthy AI commerce agent that can act as a salesperson without giving the AI unrestricted financial authority.

The product principle is:

```text
AI = Intelligence

Customer = Purchase Decision

AgentGuard = Financial Authority

Razorpay = Payment Execution
```

---

# 5. Target Users

## 5.1 Customer

Needs:

- Fast product discovery
- Personalized recommendations
- Ability to express preferences naturally
- Visual product selection
- Low-friction checkout
- Confidence that the AI cannot spend incorrectly

## 5.2 Merchant

Needs:

- Higher conversion
- Higher average order value
- Relevant upselling
- AI-native product discoverability
- Safe autonomous commerce
- Transaction visibility

## 5.3 Merchant Operations

Needs:

- Spending limits
- Agent permissions
- Transaction policies
- Auditability
- Blocked transaction visibility
- Failure visibility

---

# 6. Core User Journey

```text
Customer
    ↓
Natural-language shopping request
    ↓
AI understands intent
    ↓
Catalog search
    ↓
Visual product results
    ↓
Customer refines preferences
    ↓
Customer selects product
    ↓
AI suggests relevant upsell
    ↓
Customer accepts/rejects
    ↓
Cart created
    ↓
Customer reviews cart
    ↓
Customer explicitly confirms purchase
    ↓
AI requests payment
    ↓
AgentGuard
    ↓
ALLOW / REVIEW / BLOCK
    ↓
Razorpay Test Mode
    ↓
Payment
    ↓
Order
    ↓
Audit Trail
```

---

# 7. Canonical Demo Scenario

Merchant:

**UrbanKicks**

Catalog:

```text
Nike Air Run             ₹4,499
White / Blue
Daily training

Adidas Runner            ₹3,999
Grey
Daily training

Puma Velocity            ₹4,799
White / Grey
Road running

Performance Socks          ₹599
White
Running accessory

Running Bottle             ₹799
Black
Running accessory
```

Customer:

> "I need running shoes under ₹5,000 for daily training. I don't want black."

AI searches the structured catalog.

The UI displays actual products:

```text
┌──────────────────────────────┐
│ Product Image                │
│ Nike Air Run                 │
│ ₹4,499                       │
│ White / Blue                 │
│ Daily Training               │
│                              │
│ [Select]                     │
└──────────────────────────────┘
```

Customer:

> "I like the Nike one."

AI selects the product.

AI:

> "Performance running socks for ₹599 would complement the shoes. Would you like to add them?"

Customer:

> "Yes."

Cart:

```text
Nike Air Run          ₹4,499
Performance Socks       ₹599
-----------------------------
Total                 ₹5,098
```

Customer:

> "Buy it."

The final purchase request enters AgentGuard.

---

# 8. Product Selection Requirements

The customer must be able to **see the products before purchase**.

Every product card should display:

- Product image
- Product name
- Price
- Brand
- Color
- Relevant attributes
- Availability
- Product ID internally

The AI must never invent:

- Price
- Stock
- Color
- Product attributes
- Discounts

Product facts come from the structured catalog.

---

# 9. Preference Refinement

The customer must be able to modify preferences conversationally.

Example:

Customer:

> "I don't like black."

AI:

```text
Update:
color != black
```

Customer:

> "Show me Nike."

AI:

```text
Update:
brand = Nike
```

Customer:

> "Something with more cushioning."

AI searches for products with relevant cushioning attributes.

The AI should regenerate recommendations rather than forcing the customer to restart the session.

---

# 10. AI Commerce Agent Responsibilities

The AI agent may perform:

### Intent understanding

Convert natural language into structured requirements.

Example:

```json
{
  "category": "running shoes",
  "max_price": 5000,
  "use_case": "daily training",
  "brand": "Nike",
  "excluded_colors": ["black"]
}
```

### Product search

Call the catalog search tool.

### Product recommendation

Rank relevant products using:

- User requirements
- Product metadata
- Price
- Availability
- Merchant rules

### Product explanation

Explain why a product matches.

### Preference refinement

Update the search based on conversational feedback.

### Upselling

Suggest relevant complementary products.

### Cart management

Add/remove items based on explicit customer requests.

### Checkout preparation

Prepare the payment request after explicit customer confirmation.

---

# 11. What the AI Must NOT Control

The AI must never independently determine:

- Final authoritative price
- Final cart total
- Transaction authorization
- Spending limits
- Merchant policy
- Customer consent state
- Payment state
- Idempotency state
- Razorpay credentials

The AI can **request** payment.

It cannot **authorize** payment.

---

# 12. AgentGuard

AgentGuard is the core differentiating component.

It is a deterministic financial control plane between the AI agent and Razorpay.

```text
AI
 ↓
Payment Request
 ↓
AgentGuard
 ↓
ALLOW / REVIEW / BLOCK
 ↓
Razorpay
```

AgentGuard must never rely on an LLM to make its final authorization decision.

---

# 13. Agent Identity

Each commerce agent receives a unique identity.

Example:

```json
{
  "agent_id": "urban-kicks-agent-001",
  "merchant_id": "urban-kicks",
  "role": "commerce_agent",
  "status": "active"
}
```

AgentGuard verifies that the requesting agent is registered and active.

---

# 14. Agent Permissions

Example merchant configuration:

```text
Agent:
urban-kicks-agent-001

Allowed:
- Search products
- Recommend products
- Manage carts
- Request checkout

Payment authority:
Maximum ₹10,000 per transaction
```

The AI cannot modify its own permission.

---

# 15. Customer Consent

Before payment, the system records the exact customer-approved purchase.

Example:

```text
Cart:
Nike Air Run
Performance Socks

Approved amount:
₹5,098
```

The approval is associated with:

- Customer/session
- Cart
- Cart version
- Amount
- Timestamp

If the cart changes materially after confirmation, the previous approval becomes invalid and fresh confirmation is required.

---

# 16. Cart Integrity

AgentGuard must independently calculate/verify the cart amount.

Example:

```text
Nike Air Run:
₹4,499 × 1 = ₹4,499

Socks:
₹599 × 1 = ₹599

----------------
Total = ₹5,098
```

If the AI requests:

```text
₹50,980
```

AgentGuard compares:

```text
Cart total:
₹5,098

Requested:
₹50,980

Mismatch:
YES
```

Result:

```text
BLOCK
```

---

# 17. Transaction Limits

Merchant configuration:

```text
Maximum autonomous transaction:
₹10,000
```

Request:

```text
₹5,098
```

Result:

```text
PASS
```

Request:

```text
₹15,000
```

Result:

```text
REVIEW
```

Request:

```text
₹50,000
```

Result:

```text
BLOCK
```

For MVP, the primary implementation must support a deterministic maximum transaction limit.

---

# 18. Merchant Policies

The MVP must support at least:

### Policy 1

Maximum autonomous transaction:

```text
₹10,000
```

### Policy 2

Customer confirmation required before payment:

```text
YES
```

### Policy 3

Cart/amount mismatch:

```text
BLOCK
```

### Policy 4

Duplicate checkout attempt:

```text
BLOCK
```

Additional policy types are optional.

---

# 19. Idempotency

AgentGuard must prevent duplicate execution of the same checkout request.

Example:

```text
Checkout:
checkout_123
```

First request:

```text
checkout_123
→ ALLOW
→ Payment initiated
```

Repeated request:

```text
checkout_123
→ Already processed
→ BLOCK
```

This is an **application-level idempotency mechanism** maintained by AgentGuard.

---

# 20. Payment State

The payment lifecycle must not assume that a timeout means failure.

Example:

```text
PAYMENT_REQUESTED
       ↓
PROCESSING
       ↓
SUCCESS
```

or:

```text
PAYMENT_REQUESTED
       ↓
UNKNOWN
       ↓
Check payment status
       ↓
SUCCESS / FAILED
```

The system must avoid blindly creating a second payment when the state is unknown.

---

# 21. Razorpay Integration

The project will use **Razorpay Test Mode**.

Architecture:

```text
AgentGuard
     ↓
Application Backend
     ↓
Razorpay Test APIs
     ↓
Test Payment
```

No real money should be moved.

Test credentials must remain server-side and must never be exposed to the LLM or frontend.

The implementation should use Razorpay's documented test-mode payment flow and payment status/webhook mechanisms.

---

# 22. Payment Boundary

The most important architectural rule:

```text
LLM
 │
 │ payment request
 ▼
AgentGuard
 │
 │ ALLOW
 ▼
Backend Razorpay integration
 │
 ▼
Razorpay
```

Never:

```text
LLM
 ↓
Razorpay
```

The AI must never have direct access to the Razorpay secret key.

---

# 23. Audit Trail

Every meaningful commerce and financial action must be logged.

Example:

```text
10:01:01
CUSTOMER_INTENT

10:01:02
CATALOG_SEARCH

10:01:03
PRODUCT_RECOMMENDED

10:01:05
CUSTOMER_SELECTED_PRODUCT

10:01:07
UPSELL_SHOWN

10:01:09
UPSELL_ACCEPTED

10:01:10
CART_UPDATED

10:01:12
CUSTOMER_CONFIRMED

10:01:13
PAYMENT_REQUESTED

10:01:13
AGENTGUARD_EVALUATION

10:01:13
CONSENT = PASS

10:01:13
CART_INTEGRITY = PASS

10:01:13
POLICY = PASS

10:01:13
LIMIT = PASS

10:01:13
IDEMPOTENCY = PASS

10:01:13
DECISION = ALLOW

10:01:14
RAZORPAY_PAYMENT

10:01:15
PAYMENT_SUCCESS
```

Every guard decision should contain:

- Decision
- Reason
- Relevant check
- Timestamp
- Transaction/session ID

---

# 24. Failure Demo

This is a mandatory showcase feature.

Normal cart:

```text
Nike Air Run          ₹4,499
Performance Socks       ₹599
-----------------------------
Approved total        ₹5,098
```

Introduce a deliberately incorrect AI payment request:

```text
Requested:
₹50,980
```

AgentGuard receives:

```json
{
  "cart_total": 5098,
  "customer_approved_amount": 5098,
  "requested_amount": 50980
}
```

AgentGuard returns:

```json
{
  "decision": "BLOCK",
  "reasons": [
    "Requested amount does not match customer-approved amount",
    "Requested amount exceeds merchant autonomous limit"
  ]
}
```

Razorpay must not be called.

The UI should visibly show:

```text
EXPECTED       ₹5,098
REQUESTED      ₹50,980

❌ BLOCKED
```

---

# 25. Failure Recovery

After blocking:

```text
AgentGuard
 ↓
BLOCK
 ↓
Explain discrepancy
 ↓
Recalculate cart
 ↓
Show correct amount
 ↓
Request fresh confirmation
 ↓
Customer confirms
 ↓
AgentGuard
 ↓
ALLOW
 ↓
Razorpay
 ↓
SUCCESS
```

The cart must remain intact after the failed authorization.

---

# 26. Revenue Growth

The project must demonstrate that the AI is not merely a chatbot.

The AI contributes to merchant revenue through:

```text
Reduced discovery friction
        +
Personalized recommendation
        +
Contextual upsell
        +
Lower checkout friction
```

Primary metrics:

- Conversion rate
- Average order value
- Revenue/session
- Upsell acceptance rate

Safety metrics:

- Unsafe payment attempts blocked
- Amount mismatches blocked
- Duplicate attempts blocked
- Policy violations blocked

---

# 27. Revenue Experiment

The MVP will use a **synthetic benchmark**, not a production A/B testing system.

Run a fixed set of shopping intents through:

### Control

Traditional product discovery flow.

### Treatment

AI Commerce Agent.

Example:

```text
100 scripted intents
        ↓
┌───────────────┬───────────────┐
│ Traditional   │ AI Agent      │
│ Flow          │ Flow          │
└───────────────┴───────────────┘
        ↓
Compare outcomes
```

Measure:

```text
Conversion
AOV
Revenue/session
Upsell acceptance
Time-to-purchase
```

All reported numbers must come from actual runs of the implementation.

Synthetic results must be explicitly labeled as synthetic.

No fabricated business claims.

---

# 28. Example Metrics

The dashboard may eventually show:

```text
                    CONTROL     AI AGENT

Conversion           8.0%        11.0%
AOV                 ₹2,850       ₹3,250
Revenue/session       ₹228         ₹358
Upsell rate            0%          18%
```

These are illustrative only.

Final submission numbers must be generated from actual experiment runs.

---

# 29. Product Catalog

The MVP should contain approximately 10–20 products.

At least 5 products should be visually polished for the demo.

At least 2–3 products should support variants such as:

```text
Color
Size
```

Example:

```json
{
  "id": "shoe_001",
  "name": "Nike Air Run",
  "brand": "Nike",
  "category": "running_shoes",
  "price": 4499,
  "currency": "INR",
  "stock": 27,
  "images": [
    "/products/nike-air-run-white.jpg"
  ],
  "variants": [
    {
      "color": "White/Blue",
      "size": ["7", "8", "9", "10"]
    }
  ],
  "attributes": {
    "use_case": "daily_training",
    "cushioning": "high"
  },
  "complements": [
    "socks_001"
  ]
}
```

---

# 30. Product Search

The MVP does not require sophisticated RAG.

Use:

```text
Structured filtering
+
Keyword search
+
Optional semantic similarity
+
Deterministic metadata validation
```

Example:

```text
User:
Nike running shoes under ₹5,000, not black
```

Search filters:

```text
category = running_shoes
brand = Nike
price <= 5000
color != black
```

AI may assist with interpreting the request, but the actual product facts come from the catalog.

---

# 31. Upsell Engine

Upsells must be relevant.

Example:

```text
Running Shoes
      ↓
Running Socks
```

Good upsell:

> "Performance socks complement your running shoes."

Bad upsell:

> "Would you like a refrigerator?"

The system should track:

```text
Upsell shown
Upsell accepted
Additional cart value
```

---

# 32. Frontend

The frontend should contain three primary views.

## Customer Shopping View

Includes:

- Chat
- Product cards
- Product images
- Product attributes
- Cart
- Confirmation

## AgentGuard View

Shows:

```text
Agent
Customer
Cart
Requested amount
Approved amount

Consent       ✓
Policy        ✓
Limit         ✓
Cart          ✓
Idempotency   ✓

ALLOW / BLOCK
```

## Audit View

Shows the chronological transaction trace.

A full merchant dashboard is optional.

---

# 33. Agent Tools

The AI agent should have a small, explicit toolset.

```text
search_products()
get_product()
recommend_products()
add_to_cart()
remove_from_cart()
get_cart()
create_checkout()
request_payment()
```

Important:

```text
request_payment()
        ↓
AgentGuard
```

Never directly:

```text
request_payment()
        ↓
Razorpay
```

---

# 34. Agent System Rules

The AI agent must follow rules such as:

```text
You are a merchant commerce agent.

Your job is to help customers discover products,
make informed choices, build carts and initiate checkout.

Rules:

1. Use catalog data for all product facts.
2. Never invent prices.
3. Never invent availability.
4. Show products before purchase.
5. Respect customer preferences.
6. Never silently add products.
7. Never change a confirmed cart without customer approval.
8. Ask for explicit confirmation before final purchase.
9. Never directly call Razorpay.
10. Never bypass AgentGuard.
11. Treat AgentGuard decisions as authoritative.
12. Never expose payment credentials.
```

---

# 35. Data Model

## merchants

```text
id
name
currency
created_at
```

## products

```text
id
merchant_id
name
brand
description
category
price
currency
stock
images
variants
metadata
active
```

## customers

```text
id
merchant_id
name
email
created_at
```

## sessions

```text
id
customer_id
agent_id
status
created_at
```

## carts

```text
id
session_id
status
version
subtotal
discount
tax
total
created_at
updated_at
```

## cart_items

```text
id
cart_id
product_id
variant
quantity
unit_price
total
```

## customer_confirmations

```text
id
cart_id
cart_version
customer_id
approved_amount
confirmed_at
status
```

## orders

```text
id
merchant_id
customer_id
cart_id
amount
currency
status
razorpay_order_id
razorpay_payment_id
created_at
```

## agent_actions

```text
id
agent_id
session_id
tool
arguments
result
timestamp
```

## policies

```text
id
merchant_id
name
type
value
enabled
```

## guard_decisions

```text
id
session_id
cart_id
agent_id
requested_amount
approved_amount
decision
reasons
created_at
```

## audit_logs

```text
id
session_id
actor
action
input
decision
reason
timestamp
```

## idempotency_records

```text
id
checkout_key
status
payment_reference
created_at
```

---

# 36. API Design

## Catalog

```http
GET /catalog/search
GET /products/{id}
```

## Cart

```http
POST /cart
GET /cart/{id}
POST /cart/{id}/items
DELETE /cart/{id}/items/{item_id}
```

## Checkout

```http
POST /checkout
GET /checkout/{id}
POST /checkout/{id}/confirm
```

## AgentGuard

```http
POST /guard/evaluate
```

Example:

```json
{
  "agent_id": "urban-kicks-agent-001",
  "customer_id": "customer-001",
  "cart_id": "cart-123",
  "requested_amount": 5098,
  "currency": "INR",
  "idempotency_key": "checkout-123"
}
```

Response:

```json
{
  "decision": "ALLOW",
  "checks": {
    "agent_permission": "PASS",
    "customer_consent": "PASS",
    "cart_integrity": "PASS",
    "merchant_policy": "PASS",
    "transaction_limit": "PASS",
    "idempotency": "PASS"
  },
  "reasons": [
    "All financial authorization checks passed"
  ]
}
```

## Payments

```http
POST /payments/create
GET /payments/{id}
```

The payment creation endpoint must only execute after a valid AgentGuard decision.

## Webhooks

```http
POST /webhooks/razorpay
```

Webhook processing updates payment/order state and audit records.

---

# 37. System Architecture

```text
                         CUSTOMER
                             │
                             ▼
                 ┌─────────────────────┐
                 │  CUSTOMER SHOPPING  │
                 │         UI          │
                 └──────────┬──────────┘
                            │
                            ▼
                 ┌─────────────────────┐
                 │  AI COMMERCE AGENT  │
                 │                     │
                 │ Intent              │
                 │ Search              │
                 │ Recommendation      │
                 │ Upsell              │
                 │ Cart                │
                 │ Checkout            │
                 └──────────┬──────────┘
                            │
                      Tool Calls
                            │
            ┌───────────────┼────────────────┐
            ▼               ▼                ▼
       Catalog API      Cart API       Checkout API
            │               │                │
            └───────────────┼────────────────┘
                            ▼
                     CUSTOMER CONFIRMS
                            │
                            ▼
                    PAYMENT REQUEST
                            │
                            ▼
                ┌──────────────────────┐
                │      AGENTGUARD      │
                │                      │
                │ Agent Identity       │
                │ Permissions          │
                │ Customer Consent     │
                │ Cart Integrity       │
                │ Transaction Limit    │
                │ Merchant Policy      │
                │ Idempotency          │
                └──────────┬───────────┘
                           │
                    ┌──────┴──────┐
                    │             │
                  ALLOW          BLOCK
                    │             │
                    ▼             ▼
             Razorpay Test    Explain +
                 Mode          Recover
                    │
                    ▼
                PAYMENT
                    │
                    ▼
                  ORDER
                    │
                    ▼
                AUDIT LOG
```

---

# 38. Technology Stack

## Frontend

```text
Next.js
TypeScript
Tailwind CSS
shadcn/ui
```

## Backend

```text
Python
FastAPI
Pydantic
```

## Database

```text
PostgreSQL / Supabase
```

## AI

Use one LLM provider.

The model should handle:

```text
Intent extraction
Recommendation reasoning
Upsell reasoning
Tool selection
Natural-language responses
```

The model must not handle:

```text
Payment authorization
Price calculation
Policy enforcement
Idempotency
Final transaction state
```

## Payment

```text
Razorpay Test Mode
```

## Optional

```text
Redis
Vector search
Embeddings
```

These are not required for MVP completion.

---

# 39. Engineering Principles

### Principle 1

**AI for ambiguity.**

### Principle 2

**Deterministic code for correctness.**

### Principle 3

**The customer must explicitly approve the final purchase.**

### Principle 4

**The AI cannot directly access payment credentials.**

### Principle 5

**The AI cannot bypass AgentGuard.**

### Principle 6

**Prices come from the database.**

### Principle 7

**Cart totals are calculated deterministically.**

### Principle 8

**Every money action is logged.**

### Principle 9

**Unknown payment states are resolved before retrying.**

### Principle 10

**No fabricated metrics.**

---

# 40. MVP Acceptance Criteria

The MVP is complete only when all of the following work.

### AC-01

Customer can express shopping intent in natural language.

### AC-02

AI extracts relevant shopping requirements.

### AC-03

System retrieves actual catalog products.

### AC-04

Customer can see product images and attributes.

### AC-05

Customer can refine preferences conversationally.

### AC-06

AI recommends relevant products.

### AC-07

AI suggests a relevant upsell.

### AC-08

Customer can accept/reject the upsell.

### AC-09

Customer can build a cart.

### AC-10

Backend calculates cart total deterministically.

### AC-11

Customer can review the final cart.

### AC-12

Customer must explicitly confirm purchase.

### AC-13

AI can request payment only through AgentGuard.

### AC-14

AgentGuard verifies agent permission.

### AC-15

AgentGuard verifies customer consent.

### AC-16

AgentGuard verifies cart integrity.

### AC-17

AgentGuard enforces transaction limits.

### AC-18

AgentGuard prevents duplicate checkout execution.

### AC-19

Valid requests receive `ALLOW`.

### AC-20

Invalid requests receive `BLOCK`.

### AC-21

Allowed requests reach Razorpay Test Mode.

### AC-22

Successful test payment creates an order.

### AC-23

Razorpay payment status is reflected in the system.

### AC-24

Every financial decision creates an audit record.

### AC-25

Deliberately incorrect amount is blocked before Razorpay execution.

### AC-26

System recovers from the blocked transaction.

### AC-27

Revenue metrics can be generated from actual experiment runs.

---

# 41. Explicit Non-Goals

The following are **not required for MVP**:

- AI-to-AI buyer
- Multi-merchant marketplace
- Production payments
- Real customer traffic
- Advanced fraud ML
- Behavioral anomaly detection
- Complex merchant campaign orchestration
- Full authentication system
- Advanced RAG pipeline
- Production-grade risk scoring
- Full compliance platform
- Autonomous purchasing without customer confirmation

These may be future extensions.

---

# 42. Stretch Features

Only build after the core flow is stable.

Priority order:

### P1

Merchant analytics dashboard.

### P2

More sophisticated policy engine.

### P3

Advanced product semantic search.

### P4

AI buyer interacting with AI merchant.

### P5

Agent identity/delegation protocol simulation.

---

# 43. 13-Day Build Plan

## Day 1 — Foundation

Deliver:

```text
Repository
Backend
Frontend
Database
Environment configuration
Merchant/product schema
Sample catalog
```

---

## Day 2 — Catalog

Deliver:

```text
Product search
Product details
Product images
Variants
Filtering
```

Customer can see real products.

---

## Day 3 — AI Shopping

Deliver:

```text
Intent extraction
Catalog tool
Product recommendation
Preference refinement
```

Demo:

> "Running shoes under ₹5K, not black."

---

## Day 4 — Cart + Upsell

Deliver:

```text
Upsell engine
Add to cart
Remove from cart
Deterministic totals
Cart UI
```

---

## Day 5 — Customer Confirmation

Deliver:

```text
Final cart
Explicit confirmation
Cart version
Approved amount
Confirmation record
```

---

## Day 6 — AgentGuard Core

Deliver:

```text
Agent identity
Permissions
Transaction limit
Consent validation
Cart integrity
ALLOW/BLOCK
```

---

## Day 7 — Idempotency + Policies

Deliver:

```text
Idempotency
Merchant policy
Duplicate protection
Guard decision trace
```

---

## Day 8 — Razorpay

Deliver:

```text
Test credentials
Order creation
Payment flow
Payment status
Successful test transaction
```

---

## Day 9 — Webhooks + Payment State

Deliver:

```text
Webhook endpoint
Payment state updates
Unknown-state handling
Order state
Audit integration
```

---

## Day 10 — Failure Demo

Implement:

```text
Approved:
₹5,098

AI requests:
₹50,980

AgentGuard:
BLOCK
```

Then:

```text
Recalculate
→ Fresh confirmation
→ ALLOW
→ Razorpay
→ SUCCESS
```

---

## Day 11 — Metrics

Run the synthetic benchmark.

Measure:

```text
Conversion
AOV
Revenue/session
Upsell rate
Time-to-purchase
Blocked unsafe attempts
```

Do not fabricate numbers.

---

## Day 12 — UI + Documentation

Polish:

```text
Shopping UI
AgentGuard decision screen
Audit trail
Error states
README
Architecture diagram
Demo data
```

---

## Day 13 — Submission

Final:

```text
End-to-end test
Bug fixing
Public GitHub cleanup
Architecture verification
5-minute video
Pitch rehearsal
Final submission
```

---

# 44. 5-Minute Demo

## 0:00–0:30 — Problem

Show:

> "Ecommerce is designed for humans clicking through websites. We built an AI salesperson that can shop and transact, but cannot authorize its own spending."

---

## 0:30–1:20 — Shopping

Customer:

> "I need running shoes under ₹5,000. I don't want black."

Show:

```text
Product images
Prices
Colors
Attributes
```

Customer:

> "I like the Nike one."

---

## 1:20–1:50 — Upsell

AI:

> "Performance socks would complement the shoes."

Customer:

> "Add them."

Show:

```text
Nike Air Run       ₹4,499
Socks                ₹599
-------------------------
Total              ₹5,098
```

---

## 1:50–2:20 — Confirmation

Customer:

> "Buy it."

Show:

```text
Customer approved:
₹5,098
```

---

## 2:20–2:50 — AgentGuard

Show:

```text
Agent permission      ✓
Customer consent      ✓
Cart integrity        ✓
Merchant policy       ✓
Transaction limit     ✓
Idempotency            ✓

🟢 ALLOW
```

Execute Razorpay Test Mode payment.

Show:

```text
PAYMENT SUCCESS
```

---

## 2:50–3:40 — Failure

Ask:

> "But what happens if the AI makes a mistake?"

Inject:

```text
Requested:
₹50,980
```

AgentGuard:

```text
Approved:  ₹5,098
Requested: ₹50,980

Cart integrity     ❌
Consent match      ❌
Transaction limit  ❌

🔴 BLOCKED
```

Emphasize:

> **Razorpay was never called.**

---

## 3:40–4:10 — Recovery

Show:

```text
Correct amount
↓
Fresh confirmation
↓
AgentGuard
↓
ALLOW
↓
Razorpay
↓
SUCCESS
```

---

## 4:10–4:40 — Architecture

Show:

```text
AI Agent
   ↓
AgentGuard
   ↓
Razorpay
```

Explain:

> "AI handles intelligence. AgentGuard handles authority. Razorpay handles payment execution."

---

## 4:40–5:00 — Results

Show actual measured metrics:

```text
Conversion
AOV
Revenue/session
Upsell rate
Unsafe actions blocked
```

Finish with:

> **"AI can sell. AI cannot authorize itself."**

---

# 45. Success Metrics

## Growth

Primary:

```text
Conversion uplift
AOV uplift
Revenue/session uplift
Upsell acceptance
```

## Safety

```text
Unauthorized actions blocked
Amount mismatches blocked
Duplicate requests blocked
Policy violations blocked
```

## Reliability

```text
Payment success rate
Recovery rate
Correct handling of UNKNOWN state
```

---

# 46. Risks

| Risk | Mitigation |
|---|---|
| AI hallucinates price | Price comes only from DB |
| AI recommends wrong product | Customer sees products and chooses |
| AI changes amount | AgentGuard compares approved/cart/requested amount |
| AI bypasses payment controls | No direct Razorpay access |
| Duplicate request | Application-level idempotency |
| Payment timeout | Resolve payment state before retry |
| Product goes out of stock | Revalidate at checkout |
| Excessive upselling | Relevant complements only |
| Weak revenue evidence | Synthetic benchmark with actual logged results |
| Scope explosion | Strict MVP cutoff |

---

# 47. Repository Structure

Recommended:

```text
agentguard-commerce/
│
├── apps/
│   ├── web/
│   └── api/
│
├── services/
│   ├── agent/
│   ├── catalog/
│   ├── cart/
│   ├── checkout/
│   ├── agentguard/
│   └── payments/
│
├── database/
│   ├── migrations/
│   └── seed/
│
├── tests/
│   ├── agent/
│   ├── cart/
│   ├── guard/
│   ├── payments/
│   └── integration/
│
├── docs/
│   ├── architecture.md
│   ├── security.md
│   ├── experiment.md
│   └── demo.md
│
├── scripts/
│   ├── seed_catalog.py
│   ├── run_experiment.py
│   └── simulate_failure.py
│
├── .env.example
├── README.md
└── docker-compose.yml
```

---

# 48. Definition of Done

The project is considered buildathon-ready when a fresh environment can reproduce:

```text
1. Start application
2. Customer enters shopping request
3. AI retrieves real products
4. Customer sees products
5. Customer selects product
6. AI suggests relevant upsell
7. Customer accepts upsell
8. Cart total is calculated
9. Customer confirms
10. Agent requests payment
11. AgentGuard evaluates
12. Razorpay Test Mode payment succeeds
13. Audit trail records transaction
14. Failure scenario is triggered
15. AgentGuard blocks invalid payment
16. System recovers
17. Correct payment succeeds
18. Experiment produces metrics
```

If those 18 steps work reliably, the project is ready for submission.

---

# 49. Final Product Positioning

AgentGuard Commerce is **not**:

- A generic chatbot
- A recommendation engine
- A checkout UI
- A payment gateway
- An LLM wrapper

It is:

> **An AI commerce agent with a deterministic financial control plane.**

The product separates responsibilities:

```text
AI
↓
Discovery
Recommendation
Upsell
Conversation
Cart orchestration

CUSTOMER
↓
Product choice
Final purchase confirmation

AGENTGUARD
↓
Authorization
Limits
Consent
Policy
Cart integrity
Idempotency
Audit

RAZORPAY
↓
Payment execution
```

---

# 50. Final Product Thesis

> ## **Make merchants sellable by AI while ensuring AI cannot spend outside its authority.**

Or, more simply:

> # **AI can sell. AI cannot authorize itself.**

This is the core idea that every feature in the MVP must reinforce.