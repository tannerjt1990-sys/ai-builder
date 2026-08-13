# AI Builder Panel — Shared Contract v1.2

**Status:** FROZEN AMENDMENT
**Supersedes:** `PANEL_CONTRACT_v1_1.md` only where this document conflicts
**Authority:** Product-owner-approved Control Panel build; Master Build Charter v1.2
**Date frozen:** 2026-08-11

All worker packets for this slice must name `panel-contract-v1.2`.

## Durable run identity

The panel-generated job ID is the authoritative durable run ID for the builder subprocess it launches.

1. `builder.py` accepts optional `--run-id <id>` for `plan`, `build`, and `review` execution paths.
2. Valid IDs match `^[A-Za-z0-9_-]{1,80}$`.
3. The CLI writes all run artifacts and `events.jsonl` beneath `STATE_DIR/<run-id>/`.
4. `panel.py` generates the ID once, creates only `panel_job.log` in that directory, and passes the exact same ID through argv as `--run-id <id>`.
5. A CLI run ID may reuse a directory only when it contains the panel-launch log and no existing builder artifacts. Any other collision fails safely without overwriting files.
6. `/api/jobs/current.job_id`, structured event `job_id`, event-stream path, raw job log directory, and future durable control inbox all use the same ID.

## Verification

- CLI parser/validation tests cover valid and invalid `--run-id` values and safe collision behavior.
- Panel tests assert the spawned argv includes exactly one `--run-id` matching `job_id`.
- The live panel starts one local no-provider smoke run and verifies the job ID equals the event-stream directory name. This smoke run must not dispatch cloud workers while Cloud Lock is enabled.
