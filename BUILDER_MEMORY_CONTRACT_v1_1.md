# Builder Memory Contract v1.1.0

**Status:** frozen before report-card implementation
**Supersedes:** Builder Memory Contract v1.0.0 for outcome measurement
**Charter:** Master Build Charter v1.2.0

## Additive outcome ledger

In addition to v1.0.0 lessons, Builder Memory stores a local append-only
`outcomes.jsonl`. An outcome is an independently observed packet result, not a
model opinion. It is required for the worker report card and may be recorded for
both verified completion and safe block.

```json
{
  "outcome_id": "outcome_<uuid>",
  "schema_version": "1.1.0",
  "created_at": "ISO-8601 UTC timestamp",
  "source_run_id": "exact run ID",
  "packet_id": "exact packet ID",
  "worker": "ollama|grok|codex|claude",
  "status": "verified_complete|blocked",
  "verification_passed": true,
  "commands": ["observed command records only"],
  "changed_files": ["repo-relative paths"],
  "reason": "actual block reason or empty",
  "escalated_to": "worker name or null"
}
```

`verified_complete` requires `completed: true` and `verification.passed: true`.
Anything else records only as `blocked`; it never becomes a lesson. A record is
not written until a source run ID exists.

## Report card

The profile is derived fresh from valid outcomes. It reports only:

- attempts
- verified completions
- blocked packets
- escalations by next worker
- local completion rate

No numerical "skill" score is shown until a later contract defines an evidence
model for capability categories. That prevents fake precision such as claiming
that a worker is “87% good at React” from a few unrelated packets.

## Packet binding

Packets that participate in report-card recording must cite:

```text
CONTRACT_VERSION: Builder Memory Contract v1.1.0
CHARTER_VERSION: 1.2.0
```

The outcome recorder is post-verification only. It cannot dispatch, delete,
escalate, or alter the original packet.
