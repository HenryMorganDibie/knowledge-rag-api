# Probative: product brief

## One line

Probative answers questions from an organisation's own policies and proves every answer: each sentence is verified against
the passage it cites, each answer gets a signed receipt, and past answers are flagged the moment a cited policy changes.

## The problem

Regulated teams already use AI to answer policy questions (support macros, internal assistants, agents). Three things
block real adoption:

1. **No proof.** "The bot said 14 days" is indefensible in an audit unless you can show which version of which policy
   said so, and that the answer actually matched it.
2. **Silent decay.** Policies change weekly. Every answer given before the change is now potentially wrong, and nobody knows
   which ones.
3. **Self-contradiction.** Bulletins supersede schedules that are never reissued; both stay searchable and both get cited.

## The product

| Capability | What the buyer gets |
|---|---|
| Verified answers | Unsupported sentences never reach the user; numbers must match the source exactly |
| Signed receipts | Audit evidence per answer, verifiable offline, anchored on Solana for an independent timestamp |
| Drift detection | "Your refund policy changed on Tuesday; 214 answers cited the old clause", with webhooks |
| Contradiction scan | Conflicting obligations across the library, before an auditor finds them |
| Coverage gaps | The questions people ask that the library cannot answer |
| Agent access (MCP) | Agents query policy knowledge with the end user's permissions, nothing more |
| Paid knowledge (x402) | Publishers sell verified answers to agents per query in USDC |

## Wedge and expansion

1. **Compliance teams at fintechs, payment institutions and insurers** (first). Budget exists, audits create urgency,
   and the buyer (Head of Compliance / MLRO) values evidence over fluency.
2. **Legal**: in-house legal and mid-market firms; matter-scoped knowledge via iManage and NetDocuments.
3. **Education**: accreditation evidence, handbooks and institutional policy via Canvas.
4. **Embedded**: GRC, practice-management and LMS vendors embed Probative through the API and SDKs (revenue share).

## Pricing (starting hypothesis)

| Plan | Price | Includes |
|---|---|---|
| Developer | free up to 1,000 verified answers / month | API, SDKs, MCP, extractive mode |
| Business | platform fee + per 1,000 verified answers | drift alerts, webhooks, receipt export, connectors |
| Enterprise | USD 25k to 150k / year | SSO, VPC or customer-cloud deployment, data residency, anchoring, audit package |
| Paid knowledge | take rate on x402 volume | publisher listings, payment ledger |

## Fit with current requests for startups

- **YC, AI-Native Compliance Infrastructure**: tracks rules, flags problems, prepares reports and keeps audit trails.
  Receipts, drift and contradiction detection are exactly that.
- **YC, Software for Agents**: MCP server, SDKs, scoped agent identity.
- **YC, crypto rails and agentic commerce**: x402 paid knowledge endpoints and on-chain receipt anchoring.
- **Solana**: anchoring and x402 (USDC on Solana) qualify for the Solana Builder Program (grants, credits, go-to-market).

## What to prove next

1. Three to five design partners in compliance, each with a live library and a weekly drift report.
2. Measured outcome: hours of audit evidence preparation saved, and stale answers caught before customers saw them.
3. Validate iManage and NetDocuments in a customer sandbox; exercise Solana anchoring on devnet, then mainnet.
