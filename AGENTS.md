# AGENTS.md

## Purpose

This repository is developed with a two-layer AI workflow:

- ChatGPT on mobile: strategy, research design, product decisions, risk boundaries, task definition, acceptance review.
- Codex on desktop: repository inspection, implementation, tests, debugging, refactoring, and engineering reports.

The Git repository is the single source of truth between ChatGPT and Codex.

## Mandatory Codex startup sequence

Before making changes, read in this order:

1. `AGENTS.md`
2. `docs/CHATGPT_CODEX_BRIDGE.md`
3. `docs/CURRENT_STATE.md` if present
4. the active file under `tasks/`
5. relevant source code and tests

Do not infer project decisions from old chat history when repository documentation gives an explicit answer.

## Decision boundaries

Codex MAY:
- inspect and explain the existing implementation;
- propose engineering alternatives;
- implement an explicitly approved task;
- add tests, diagnostics, documentation, and safe refactors needed for that task;
- report inconsistencies or architectural risks.

Codex MUST NOT independently:
- change investment objectives or trading philosophy;
- invent or change trading signals, scoring semantics, risk limits, position sizing, entry/exit rules, or live-execution permissions;
- turn an analysis system into an autonomous execution system;
- enable live trading, API-key use, withdrawals, or secret-bearing integrations unless an explicit task authorizes them;
- silently change accepted architecture to make implementation easier.

When a product/trading decision is needed, stop at a clear recommendation and return the decision to ChatGPT/user.

## Safety defaults

- Analysis/research first.
- Deterministic and testable components preferred over opaque automation.
- Paper/simulation mode is the default whenever execution is involved.
- No secrets in source, logs, fixtures, commits, issues, or generated reports.
- Any future live-trading capability must be isolated behind an explicit interface and disabled by default.

## Language convention

When reporting to the user, keep English technical terms followed by a Chinese explanation where practical, e.g. `Out-of-Sample (样本外)`.

## Completion report

At the end of every task, report:

1. What changed
2. Files changed
3. Tests/commands run and results
4. Assumptions made
5. Remaining risks or open decisions
6. Suggested next task

Do not begin the next task automatically unless instructed.
