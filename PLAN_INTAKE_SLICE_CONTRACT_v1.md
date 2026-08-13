# AI Builder Plan Intake Slice Contract v1.0.0

**Status:** frozen before dispatch

**Charter:** Master Build Charter v1.2.0

**Base checkpoint:** `71a2419db6b736588d79139e989cf938b124bdf6`
**Scope:** the next vertical slice only — usable plan intake, project history,
and the approved dark visual tokens. No build execution UI in this slice.

## User outcome

A user can choose a real local repository (from persisted history or by typing
an existing directory), describe work, choose a lead, press **PLAN**, and see a
real planning job and its saved conversation appear. The control panel never
pretends a plan was started, and it never exposes an unsupported control.

## Frozen visual direction

- White readable UI text on `#181818` canvas and `#221F20` offset panels.
- Use a clean rounded system/sans stack (`Inter`, `Segoe UI`, system fallback)
  for interface and conversation text; monospace stays limited to IDs and
  compact metadata.
- Motion remains Framer Motion, brief, restrained, and reduced-motion safe.

## Backend/UI contracts

### `GET /api/projects`

Returns only validated local repository paths that have previously been used
by a successful accepted `POST /api/plan` request:

```json
{"projects":[{"path":"G:\\repo","label":"repo","last_used_at":"ISO-8601"}]}
```

The endpoint does not scan drives, invent projects, read personal files, or
expose a path that is no longer an existing directory.

### `POST /api/plan`

Existing endpoint remains authoritative:

```json
{"repo":"existing local directory","task":"1-2000 chars","lead":"auto|codex|ollama|grok|claude"}
```

On accepted dispatch it returns the durable `job_id` and records the repo in
project history. `202` means the job was started, not that planning completed.
All other responses render their real error.

## Packet dependency map

| Packet | Owner | Isolated branch/worktree | Editable files | Depends on |
|---|---|---|---|---|
| `qwen-visual-tokens-v1` | Qwen Local | `qwen-plan-intake-visuals` | `ui_next/app/styles.css` | none |
| `grok-project-history-v1` | Grok Build | `grok-plan-intake-api` | `panel.py`, `tests/test_panel.py` | none |
| `qwen-plan-intake-ui-v1` | Qwen Local | fresh post-integration worktree | `ui_next/app/page.tsx` | verified Grok project API + verified visual tokens |

No worker may edit a file owned by another active packet. Qwen's later UI
packet receives the frozen endpoint contract and evidence from the two prior
packets; it does not use mock project data.

## Verification gates

1. Each worker reports only actual paths, diff, commands, and output.
2. Foreman independently checks path ownership and diffs in each worktree.
3. Backend packet runs `python -m unittest tests.test_panel -v`.
4. UI packet runs the production Next.js build from the NTFS build workspace.
5. Foreman tests `GET /api/projects`, `POST /api/plan`, duplicate rejection,
   invalid-directory rejection, and actual manifest/run creation.
6. Foreman checks desktop and 390px browser behavior, keyboard focus,
   reduced-motion behavior, empty/error/loading states, and no horizontal
   overflow.
7. Every passing packet is committed before dependent work begins.

## Worker operating rules

- Qwen starts with its bounded packet and gets the next safe packet after
  independent verification.
- Grok receives its own non-overlapping packet in parallel while Cloud Lock is
  deliberately off for this authorized slice.
- If Qwen blocks, its preserved exact packet moves to Grok. If Grok blocks,
  Codex takes the exact packet only after reviewing the evidence.
- Codex is Foreman/reviewer/integrator in this slice, not the default
  implementation worker.
- No deletion, dependency installation, credential access, broad refactor, or
  work outside an owned file is approved by this contract.
