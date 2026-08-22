# TASK-001 — Audit Darwin2 Fit for the AI Research Operating System

## Objective (目标)

Determine how the existing Darwin2 repository fits into the broader AI-assisted Web3 / crypto investment research system defined in `docs/CHATGPT_CODEX_BRIDGE.md`.

This is an audit and architecture-mapping task first. Do not redesign or rewrite the system unless a tiny documentation-only change is required to make findings clear.

## Context (背景)

The user wants AI to extend research breadth and depth beyond what can be done manually, with the eventual goal of improving portfolio decisions and profitability.

Darwin2 already appears to implement part of the quantitative validation / opportunity-ranking stack. Before adding new capabilities, we need a repository-grounded assessment of:

- what Darwin2 actually does today;
- where data enters and outputs leave;
- which research questions it can already answer;
- which capabilities are missing;
- which parts should remain outside Darwin2.

## Required work

1. Read `AGENTS.md`, `docs/CHATGPT_CODEX_BRIDGE.md`, README, configs, core modules, training modules, scripts, tests, and any design docs.
2. Map the actual current architecture and data flow.
3. Identify the real scoring, training, validation, and portfolio-analysis capabilities.
4. Identify assumptions, hard-coded semantics, major limitations, and technical debt that matter for research quality.
5. Classify capabilities into these layers:
   - Research intelligence
   - Quantitative validation
   - Opportunity ranking
   - Monitoring
   - Controlled execution
6. Identify what should NOT be added to Darwin2 because it belongs in a separate service/layer.
7. Propose 3–7 next engineering tasks in dependency order.

## Non-goals (明确不做什么)

Do NOT:
- change trading logic;
- change scoring thresholds or signal semantics;
- add new trading signals;
- enable live trading;
- add exchange secrets;
- perform a broad refactor;
- assume README claims are correct without checking code.

## Deliverables

Create:

`docs/DARWIN2_SYSTEM_AUDIT.md`

It should contain:

1. Executive summary
2. Current architecture
3. Current data flow
4. Capability matrix by system layer
5. What Darwin2 already does well
6. Gaps and limitations
7. Boundary recommendations
8. Risk/quality concerns
9. Recommended next tasks in dependency order
10. Questions requiring user/ChatGPT decision

Also create or update:

`docs/CURRENT_STATE.md`

This file should be concise and state the repository's current confirmed status after the audit.

## Acceptance criteria (验收标准)

- Every material architecture claim is backed by actual repository code/config/tests.
- README and implementation mismatches are explicitly called out.
- Recommendations distinguish product/trading decisions from engineering decisions.
- No trading behavior is changed.
- No production/live execution is enabled.
- The output is usable by ChatGPT as the next mobile-side decision input.

## Completion report

Return:

1. Summary of findings
2. Files created/changed
3. Commands/tests run
4. Important mismatches or risks
5. Decisions needed from the user
6. Recommended TASK-002
