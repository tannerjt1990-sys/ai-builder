# AI Builder Master Build Charter v1.0.0

This is the governing framework for every provider, worker, project, and future
application run through AI Builder. A worker's claimed completion is never
evidence of completion.

## Universal delivery gate

No implementation begins until a plan has a frozen shared contract. Every task
packet cites this charter version, its plan ID, and its repository ID, and names
one owner, allowed files, forbidden scope, acceptance criteria, verification,
and escalation conditions. Two active packets may not own the same editable
file. A later packet starts only after the prior packet independently passes.

## Independent verification

The foreman checks the actual result after every material action: repository
boundary for reads; exact diff, ownership, and static checks for edits; command
exit code and output for commands; and real rendered evidence for UI work.
Required evidence is an artifact, command result, test output, Git diff, or
browser result. Worker narration never substitutes for proof.

## Safe change control

Workers do not delete, remove, move, rename, overwrite user data, install
unreviewed dependencies, change credentials, or perform broad refactors by
default. Those actions stop at `WAITING_FOR_APPROVAL` with exact target, reason,
impact, and rollback information. Work remains on an isolated branch or a
disposable proof repository until review and required checks pass.

## Test-first quality standard

Every feature has measurable acceptance criteria before work begins. Where
practical, an automated test fails first, then the smallest change makes it
pass. A feature without appropriate automated coverage is incomplete.

Default web checks are TypeScript, ESLint, Prettier, Vitest/React Testing
Library, API contract/integration tests, and Playwright interaction checks.
Important interfaces include responsive screenshots at 390px, 768px, 1366px,
and 1920px. Docker is used when reproducible service/deployment parity matters;
it is not a substitute for testing or required for a small disposable proof.

## UI quality standard

UI must flow naturally. No accidental overlays, clipped or overlapping controls,
empty orphaned chat threads, fake progress, inaccessible keyboard traps, or
broken narrow-screen layouts. Important controls are checked for visible,
loading, empty, error, success, keyboard, touch, resize, reload, and rapid
interaction behavior. Motion is checked for interruption and reduced-motion.
Chat remains chronological, survives reload, and renders only real events.

## Standard frontend house stack

Unless a documented technical constraint requires otherwise, applications use:

`Next.js + React + TypeScript + App Router + Tailwind CSS + shadcn/ui + Base UI
primitives + Motion for React`.

Aceternity UI and Magic UI are adapted enhancement sources, not a second design
system. Lenis is used only when it adds real value. React Three Fiber/Three.js
is reserved for genuine 3D; core navigation never depends on WebGL.

Before parallel UI work, freeze shared colors, surfaces, typography, spacing,
radius, shadows, control states, icons, motion, breakpoints, and
loading/error/empty patterns. Workers use approved primitives rather than
creating competing dropdowns, drawers, buttons, chat composers, or modals.

## Reuse, roles, and auditability

Proven components become the AI Builder UI Kit with source, variants, examples,
accessibility/interaction/responsive tests, and visual evidence. Provider choice
never relaxes ownership, verification, safety, or acceptance criteria. Every run
records assignments, contract version, handoffs, blockers, repairs, evidence,
and an independent final grade when grading is enabled. Cloud Lock remains
authoritative, and a final grader uses a fresh read-only session.
