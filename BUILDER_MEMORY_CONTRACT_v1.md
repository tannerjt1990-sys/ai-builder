# Builder Memory Contract v1.0.0

**Status:** frozen before implementation
**Charter:** Master Build Charter v1.2.0
**Scope:** local, verified lessons and retrieval only. This is not model training.

## Purpose

Builder Memory turns independently verified task outcomes into compact, reusable
lessons. Before a local Qwen packet starts, the foreman may retrieve at most five
relevant proven lessons and attach them as optional context. A lesson never grants
extra file, command, deletion, or provider permissions.

## Storage

All memory stays below `.builder_state/memory/`:

```text
memory/
  lessons.jsonl              append-only proven and rejected lessons
  skills.jsonl               append-only promoted recipes
  profiles.json              derived worker statistics; rebuildable
```

No chat transcript is copied into memory. Original run artifacts remain the
source of truth and are referenced by run ID and evidence paths.

## Lesson envelope

Every persisted lesson is one JSON object with these required fields:

```json
{
  "lesson_id": "lesson_<uuid>",
  "schema_version": "1.0.0",
  "status": "proven|rejected",
  "created_at": "ISO-8601 UTC timestamp",
  "source_run_id": "exact run ID",
  "packet_id": "exact packet ID",
  "worker": "ollama|grok|codex|claude",
  "task_summary": "short bounded task description",
  "tags": ["lowercase", "stable", "tags"],
  "attempt_summary": "what was tried",
  "blocker_summary": "empty only when no blocker occurred",
  "repair_summary": "verified repair or empty",
  "lesson": "reusable instruction",
  "when_not_to_use": "guardrail",
  "evidence": {
    "verification_passed": true,
    "commands": ["exact successful command"],
    "changed_files": ["repo-relative path"],
    "artifact_paths": ["run-relative evidence path"]
  }
}
```

`status: proven` is accepted only when `verification_passed` is exactly `true`,
at least one command is recorded, and all evidence paths are relative and
non-traversing. `rejected` lessons are retained for audit but are never retrieved
for a worker packet.

## Retrieval

Input: a bounded task string and optional tags.

Output: zero to five `proven` lessons ranked deterministically by normalized tag
overlap first, then task-word overlap, then newest timestamp. Duplicates, invalid
records, unrelated conversation text, and rejected lessons are excluded.

Returned lesson fields are only: `lesson_id`, `task_summary`, `lesson`,
`when_not_to_use`, `tags`, and `source_run_id`.

## Promotion to a skill

A skill recipe is not automatic. A foreman may promote a pattern only after at
least three distinct proven lessons with matching tags and no conflicting
guardrails. Promotion records the source lesson IDs and retains all evidence.

## Non-goals

- No neural fine-tuning or weight changes.
- No cloud call, provider dispatch, or API key storage.
- No autonomous task reassignment.
- No permission expansion or bypass of the Qwen adapter.
- No import of entire chats, raw terminal logs, or unverified claims.

## Worker packet binding

Every implementation packet for this slice must cite:

```text
CONTRACT_VERSION: Builder Memory Contract v1.0.0
CHARTER_VERSION: 1.2.0
```

It must name the exact allowed files and use the existing verification gate.
