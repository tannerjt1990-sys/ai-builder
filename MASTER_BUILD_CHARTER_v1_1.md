# AI Builder Master Build Charter v1.2.0

This version supersedes v1.1.0 for new plans. AI Builder is an **AI software
factory operating system**, not a prompt that asks one model to write an app.
The same framework governs every provider, project, and future build.

## 1. Product blueprint before implementation

Every build begins with a product blueprint: target user, problem, primary
journey, MVP scope, exclusions, success measures, risks, technical constraints,
and decisions that need user approval. The Foreman owns engineering discipline;
the user approves consequential product, cost, privacy, and irreversible change
decisions rather than acting as the manual CTO.

## 2. Frozen contract and dependency-led execution

Before implementation, freeze the product blueprint, shared interface contract,
design specification (when UI exists), task dependency map, and packet owners.
Build order follows actual dependencies, not a universal database-first rule:

- interaction-heavy products may prove typed mock UI and behavior before backend;
- data/security-heavy products may prove schema, services, and API contracts first;
- a vertical slice is preferred once both sides are understood.

Every task packet cites this charter, the frozen contract, exact plan ID,
repository ID, workspace/worktree, owner, allowed files, forbidden scope,
acceptance criteria, verification, Git checkpoint requirement, and escalation
conditions. Packets may run in parallel only when editable ownership and
dependencies do not overlap.

## 3. Isolated work and Git savepoints

Normal implementation occurs in an isolated branch/worktree or disposable proof
repository. Workers never share a writable workspace unless their file ownership
is explicitly identical and serialized. A verified packet produces a reviewable
Git checkpoint before dependents begin. Main/project integration happens only
after review, evidence, and the appropriate quality gate pass.

## 4. Evidence-based quality gates

No task is complete because a worker says it is. The Foreman verifies reads,
exact diffs, path ownership, commands, exit codes, test output, and actual UI
behavior. Each packet has measurable acceptance criteria and the smallest useful
unit/component, integration/contract, and browser/end-to-end evidence.

For important UI work, automation checks the live interface at 360px, 390px,
768px, 1366px, and 1920px. It verifies desktop/mobile behavior, keyboard/touch,
outside click/Escape, resize, reload/state restoration, loading/error/empty
states, motion/reduced-motion, accessibility, and visual regressions. Screenshots
are evidence, not decoration. Fake progress and worker-written status claims are
not evidence.

Failure returns a bounded repair packet to the responsible owner. Passing a
quality gate unlocks the Git checkpoint and only then unblocks dependents.

## 5. Safe change control

Workers do not delete, remove, move, rename, overwrite user data, install
unreviewed dependencies, change credentials, or perform broad refactors by
default. Those actions stop at `WAITING_FOR_APPROVAL` with exact target, reason,
impact, rollback, and verification plan. Provider choice never weakens this.

## 6. Test-first and reproducible delivery

Features have measurable acceptance criteria before code. Where practical, tests
fail first and the smallest implementation makes them pass. A feature without
appropriate automated coverage is incomplete. Use TypeScript, ESLint, Prettier,
Vitest/React Testing Library, contract/integration tests, and Playwright as the
default web verification toolkit. Use Docker or equivalent when deployment or
service parity risk justifies it; it does not replace testing.

## 7. Frontend house stack and registry

Unless a documented requirement says otherwise, application UI uses:

`React + TypeScript + Next.js when appropriate + Tailwind CSS + shadcn/ui + Base
UI + Motion for React`.

Aceternity/Magic UI are adapted effect sources, not competing design systems.
Lenis is used only where smooth scrolling creates real value. Three.js/React
Three Fiber is only for genuine 3D and never gates core navigation.

Before parallel UI work, freeze colors, surfaces, typography, spacing, radius,
shadows, control states, icons, motion, breakpoints, and loading/error/empty
patterns. Proven components graduate to the **AI Builder Registry** with source,
versions, examples, accessibility/interaction/responsive tests, and visual
evidence. Future builds compose these approved components instead of repeatedly
inventing dropdowns, drawers, sidebars, chat composers, cards, and layouts.

## 8. Roles and audit trail

Codex is foreman/integration owner. Qwen and Grok are scoped build workers only
when their tool capability is proven. Claude is a bounded, on-demand architecture
consultant. A final Grok grade is a fresh, read-only session separate from any
Grok build work. Cloud Lock remains authoritative.

Every run retains blueprint, contract, dependency map, assignments, workspaces,
handoffs, blockers, repairs, evidence, Git savepoints, and final grade. This is
how AI Builder becomes increasingly reliable and less expensive over time.

## 9. Verified escalation ladder and no-lost-work rule

Every governed packet starts with the least costly capable worker. Local Qwen
gets first priority for bounded, repetitive, low-risk work. A worker is never
allowed to mark a packet complete without the same independent evidence gates
required of every provider.

If the active worker stalls, fails required verification, exceeds its bounded
retry limit, or reports a genuine permitted blocker, the Foreman preserves the
exact packet, frozen contract version, repository/worktree, current diff,
actual tool/test output, completed steps, remaining acceptance criteria, and
blocker evidence. It then escalates the *same bounded packet* in this order:

1. local Qwen or another approved local worker;
2. an approved low-cost OpenAI or OpenRouter coding model (for example a mini
   tier), when Cloud Lock is deliberately disabled for that packet;
3. a stronger coding model only if the lower-cost escalation also cannot verify
   the packet; and
4. a top-tier model only for demonstrated high-complexity or integration work.

Escalation does not broaden editable scope, bypass sandboxing, weaken approval
rules, or re-run already verified work. The new worker receives only the
evidence-backed handoff needed to complete the packet. Its result goes through
the same diff, ownership, command, test, UI, and Git checkpoint gates before
dependents unlock. A failed handoff remains visible as `BLOCKED` with evidence;
no packet may be silently dropped, falsely passed, or left without a next owner.
