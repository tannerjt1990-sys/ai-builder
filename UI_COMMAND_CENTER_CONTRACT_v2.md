# AI Builder Command Center UI Contract v2.0.0

**Status:** frozen before implementation
**Scope:** first visual slice — conversation sidebar, chat workspace, composer.

## Product intent

AI Builder must feel like a calm desktop command center: a refined, monochrome
terminal interface for supervising real work. It is not a hacker parody and it
does not use simulated progress, fake worker dialogue, or decorative controls.

## Visual language

- Near-black canvas, soft white foreground, and gray hierarchy.
- A single signal color is reserved for a genuine failure; all other status is
  monochrome.
- Monospace is used for labels, command prompts, IDs, and worker metadata;
  readable system text is used for conversation content.
- Panels use hairline borders, restrained shadows, deliberate whitespace, and
  clear hover states.

## Layout

Desktop: persistent conversation sidebar, central chat workspace, optional
evidence drawer. Mobile: the conversation sidebar becomes a focus-trapped
slide-out drawer with Escape/backdrop close behavior.

The first slice includes only the conversation sidebar and chat workspace.
Evidence remains behind a non-disruptive drawer trigger until its later slice.

## Real-data rules

- Conversation list comes only from saved foreman runs.
- Chat entries come only from JSONL events for the selected run.
- A queued user message appears only after its durable API call succeeds.
- Cloud Lock and worker activity come only from the current backend API.

## Composer and commands

- One composer is the control surface.
- Normal text queues a real instruction for `foreman` at the next safe
  checkpoint.
- `/` opens a small command menu.
- `/stop` is visible only while the backend capability says stop is available.
- Unsupported pause, resume, replan, and grade controls are not rendered.
- A send failure preserves typed text and presents the real backend reason.

## Motion

Framer Motion is used for drawer entry/exit, selected-conversation movement,
message arrival, command-menu reveal, and subtle hover elevation. Motion uses
short spring/tween transitions and obeys `prefers-reduced-motion`.

## Technical boundary

Next.js App Router static export replaces only the Vite visual shell. The Python
foreman remains the API, event store, process owner, and launcher engine.
