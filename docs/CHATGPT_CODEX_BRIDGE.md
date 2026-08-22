# ChatGPT ↔ Codex Bridge

## Project intent

The user works in cross-border payments and wants to use AI to extend research and decision-making capacity in Web3 and crypto investing beyond what personal time and manual analysis can reach.

The goal is not simply to make ChatGPT answer questions faster. The goal is to build a repeatable AI-assisted investment research system that can:

- explore broader opportunity sets;
- investigate hypotheses more deeply;
- systematize market research and signal evaluation;
- convert research into testable, auditable workflows;
- gradually improve portfolio decision quality;
- preserve human approval over material trading and risk decisions.

## Current role split

### ChatGPT / Work (工作)
Use for:
- research framing;
- hypothesis generation;
- market/strategy research;
- architecture and workflow design;
- portfolio/risk reasoning;
- task definition;
- acceptance review;
- deciding whether a finding should enter the production research system.

### Codex
Use for:
- inspecting the repository;
- implementing approved research/data/backtest/analysis tasks;
- writing tests and reproducible scripts;
- debugging;
- producing machine-readable outputs and engineering summaries;
- maintaining project state in Git.

## Working principle

ChatGPT and Codex do not need to share chat history. They share project truth through Git.

Every meaningful engineering task should become a task file under `tasks/`. Codex should execute that task against the actual repository. At completion, Codex should update the relevant project-state documentation rather than relying on conversation memory.

## Research direction established in ChatGPT

Primary focus:
- Web3 applications;
- crypto markets and trading;
- portfolio expansion;
- using AI to reach research breadth/depth that the user could not practically achieve alone.

Desired end state:

A research operating system where AI helps discover, filter, test, compare, and monitor opportunities, while the user remains the final decision maker for capital allocation and material risk.

## Near-term system layers

The broader program should evolve in stages rather than jump directly to autonomous trading:

1. Research intelligence layer
   - market/theme discovery
   - project/protocol research
   - macro and crypto-native catalysts
   - structured evidence collection

2. Quantitative validation layer
   - signal definitions
   - historical testing
   - Out-of-Sample (样本外) validation
   - regime/context analysis
   - portfolio exposure and drawdown analysis

3. Opportunity ranking layer
   - compare long/short opportunities
   - compare multiple horizons
   - confidence/evidence scoring
   - reject weak or poorly supported ideas

4. Monitoring layer
   - track conditions and invalidate stale theses
   - surface material changes

5. Controlled execution layer, only after research and monitoring are robust
   - deterministic execution infrastructure
   - explicit risk controls
   - paper/simulation first
   - live trading only by separate explicit approval

## Relationship to Darwin2

`newdarwin` / Darwin2 already represents part of the quantitative validation and opportunity-analysis layer. Its existing README defines a clean analysis core with:

- long/short tracking;
- multiple horizons;
- symmetric TP/SL outcome labels;
- signal-level probabilities;
- manifest generation;
- opportunity analysis;
- rolling and portfolio Out-of-Sample (样本外) diagnostics.

The immediate objective is therefore NOT to rewrite Darwin2 blindly. First determine exactly what it already covers, what is missing relative to the broader AI research operating system, and where its boundaries should remain.

## Governance rule

A finding becomes part of the system only after passing this sequence:

Research idea → explicit hypothesis → data/measurement definition → reproducible test → validation → review → accepted system change.

Codex must never skip directly from an interesting idea to changing live scoring/trading behavior.

## Handoff format

For each new task, ChatGPT should define:

- Objective (目标)
- Context (背景)
- Questions to answer
- Required changes
- Non-goals (明确不做什么)
- Acceptance criteria (验收标准)
- Tests / evidence required
- Decisions that must be returned to the user

Codex returns:

- findings;
- implementation summary;
- evidence/test results;
- unresolved decisions;
- next recommended task.

## Language preference

When communicating technical concepts to the user, append Chinese explanations after English terms to reduce ambiguity.
