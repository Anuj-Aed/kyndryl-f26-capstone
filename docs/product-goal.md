# Product goal: governed business agents

## Purpose

Let a business user state an outcome, give an agent bounded authority to pursue
it, and see what the agent did. The user should not need to predict the
exception or tell the agent how to handle a routine exception.

The first vertical slice is Caldwell keyboard replenishment with Brenner as the
supplier:

1. A Caldwell user issues a grant for the procurement agent. The UAT request
   specifies Brenner, a USD 12,000 total limit, and an exact expiry.
2. The user starts the goal: **Keep keyboard stock replenished.**
3. The agent receives the replenishment work and works through it without a
   human advancing each step.
4. Brenner's UAT response is a deterministic supplier fixture. It is presented
   to the agent as an ordinary supplier message; the timeline labels it as a
   scripted UAT fixture for transparency.
5. The agent decides whether it can proceed. Each business application checks
   the actual grant at the protected action. Permitted actions proceed
   automatically. A refusal stops the agent before its next protected action.
6. A designated Controller can review a refusal and do permitted business work
   under their own Odoo account. The refusal is retained and the human action is
   linked to it; the human does not rewrite the agent's authorization decision.
7. The run view connects the goal, grant, supplier messages, agent actions,
   PortAuth decisions, saved business state, and any Controller follow-up.

## Product rules

- **Goal and authority are separate.** The goal describes the business outcome.
  The credential limits what the agent may do while pursuing it.
- **The user supplies intent, not a known exception.** The replenishment agent
  discovers the supplier issue from incoming business events.
- **Authorization is enforced by the receiving application.** An agent's local
  reasoning or a preview permit is not authority to write a business record.
- **No human gate on an authorized action.** Human intervention is for a refusal,
  uncertainty, or exception the agent cannot safely resolve.
- **Human action has its own identity.** It uses ordinary Odoo permissions and
  is recorded separately from the agent's denied attempt.
- **The audit trail is run-centered.** A reviewer can follow one run from the
  goal and grant to each attempted action and its final outcome.
- **Scripted counterparties are fixtures.** They make UAT repeatable and are
  visibly labeled. They are not represented as autonomous supplier agents.

## UAT slice boundaries

The current hosted slice is a single replenishment run started by the tester
from the Caldwell credential record. The tester-created grant is passed to the
run, and each company verifies it on protected actions. The agent and runtime
are deterministic Python services. They do not continuously monitor inventory
or start work on their own. Brenner's offer is a scripted UAT fixture delivered
after the goal starts.

The run view shows the run's goal, grant ID, supplier message, and action
results. Odoo's authorization-decision list remains the detailed source for
native decision and audit records; the run ID is also recorded in the
credential administration audit. The Controller follow-up supports a denied
purchase-line action by recording a separately attributed human change. A
separate denied-payment workflow remains available.

The six acceptance checks in `UAT_README.md` still need to be run against the
deployed build before reporting them as passed. In particular, the standard
hosted S01 path does not by itself exercise every denial fixture, revocation
race, or auditor export case.

## Acceptance criteria for the first UAT slice

- The tester can issue the requested vendor, amount, and expiry grant using
  business terms; technical audience and agent identity are supplied by the
  configured agent/system.
- The launched run names the exact grant ID it will use. It fails closed if the
  grant is missing, expired, revoked, for another agent, or lacks a required
  audience/permission.
- The runtime supplies the issued token to the agent without displaying it in
  the browser timeline or copying it into a public artifact.
- The user starts one replenishment run. Its supplier fixture and authorized
  agent actions then proceed without per-action human clicks. This is not a
  background inventory monitor.
- Brenner's UAT offer is visibly marked as a scripted fixture. The agent is
  not told in advance that an exception is coming.
- A protected action after expiry or revocation is denied by the receiving
  application; the run halts before another protected action and records the
  denial and native audit reference.
- A refusal creates a Controller follow-up linked to that denial. Any resulting
  human action is performed under the Controller's own Odoo identity and shown
  as a distinct event.
- A reviewer can find the goal, grant, messages, attempted actions, decisions,
  persisted changes, refusal, and human resolution from the run's audit view.

## Agent reasoning model

The current buyer simulation is deterministic Python, not an LLM. The first UAT
slice can use a deterministic replenishment policy for a bounded scenario: it
observes a stock/reorder event, evaluates the supplier response, and chooses an
action using the grant and business rules. Open-ended natural-language
instruction following is a separate capability and must not be implied unless
an LLM integration is added and evaluated.
