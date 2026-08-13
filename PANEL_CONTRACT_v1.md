# AI Builder Panel — Shared Contract v1

**Status:** FROZEN  
**Plan:** `.builder_state/20260811_154533/FINAL_PLAN.md`  
**Planning lead:** Claude  
**Date frozen:** 2026-08-11  

All workers implementing the AI Builder Control Panel must implement against this contract exactly. Amendments require written approval from the planning lead (Claude) before any worker begins implementing the amended section.

---

## 1. Event Schema (authoritative from `builder.py:69-85`)

```json
{
  "time": "2026-08-11T15:30:00",
  "job_id": "20260811_153000",
  "type": "status" | "message" | "grade",
  "phase": "planning" | "build" | "verification" | "repair" | "grading" | "approval",
  "worker": "codex" | "claude" | "grok" | "ollama" | "foreman",
  "status": "started" | "completed" | "failed",
  "message": "<string, max 700 chars>",
  "artifact": "<allowlisted filename>",
  "score": 88,
  "verdict": "SHIP" | "REPAIR" | "FAIL",
  "command": "<verification command string>",
  "exit_code": 0
}
```

Optional fields (`artifact`, `score`, `verdict`, `command`, `exit_code`) are **omitted** (not null) when not applicable.

**UI derivation rules — no simulation:**
- Worker badges derive ONLY from events in the stream for that `job_id`
- `started` → spinner; `completed` → green; `failed` → red
- No terminal event for ≥30s with no new events → gray `stalled`
- Never seen in events → `pending` (no spinner)
- Grade score + verdict from `type: "grade"` events ONLY; never parse markdown text
- No client-side worker state generation; no mock timers; no fake progress

---

## 2. API Contract (version 1)

### Read-Only Endpoints

| Method | Path | Success | Notes |
|---|---|---|---|
| GET | `/health` | 200 `{"status":"ok","state_dir":"...","run_count":<n>}` | |
| GET | `/api/runs` | 200 array | Newest-first; NO `council_outputs`, NO `final_plan` blob |
| GET | `/api/runs/<run_id>` | 200 detail | `incomplete: true` if no manifest |
| GET | `/api/runs/<run_id>/events?after=<N>` | 200 `{"events":[...],"total":<n>}` | 0-indexed |
| GET | `/api/runs/<run_id>/artifacts/<name>` | 200 plain text | Allowlist enforced |
| GET | `/api/jobs/current` | 200 job status | |

### Run Summary Fields (for `/api/runs` list)

```json
{
  "run_id": "20260811_153302",
  "status": "planned",
  "created_at": "2026-08-11T15:33:02",
  "task": "...",
  "selected_lead": "codex",
  "final_plan_valid": true,
  "has_grade": false,
  "has_events": true,
  "incomplete": false
}
```

### Command Endpoints

**POST /api/plan**
```
Body: { "task": string[1-2000], "repo": string[existing dir], "lead"?: enum }
202: { "job_id": "...", "status": "started" }
400: task/lead/repo invalid
409: { "error": "job already running", "job_id": "<current>" }
```

**POST /api/build**
```
Body: { "plan_id": string[UUID], "repo": string[existing dir] }
202: { "job_id": "...", "status": "started", "plan_id": "..." }
400: plan_id not UUID-shaped or repo missing/invalid
403: { "error": "repo identity mismatch" }
404: { "error": "no matching plan" }
409: { "error": "plan not in buildable state: <status>" } | { "error": "job already running" }
410: { "error": "plan expired" }
```

**DELETE /api/jobs/current**
```
200: { "cancelled": true, "job_id": "..." }
404: { "error": "no job running" }
```

**Error shape invariant:** ALL 4xx/5xx → `{"error":"<human-readable reason>"}`. No tracebacks. No internal paths. No config values. No env details.

### Polling Rules
- RunList: every 5s while any job running; every 30s when idle
- Events: every 2s while run active; stop when status terminal OR `type: "grade"` + `worker: "foreman"` + `status: "completed"` received
- `after` increments by received event count each successful poll

---

## 3. Plan-Approval Contract

Must replicate `builder.py:293-327` without importing it:

1. Validate `plan_id`: `^[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}$`
2. `repo_id = hashlib.sha256(str(Path(repo).resolve()).encode('utf-8')).hexdigest()`
3. Scan `STATE_DIR/*/PLAN_MANIFEST.json`; match requires ALL of:
   - `manifest["plan_id"] == plan_id`
   - `manifest["repo_id"] == repo_id`
   - `manifest["status"] in {"planned", "approved"}`
4. No match → 404
5. `created_at` > 7 days ago → 410
6. Match: write `status = "approved"`, `approved_at = now().isoformat(timespec="seconds")`
7. Compare on `repo_id` hash ONLY (not `repo` string path — Windows case-insensitive)
8. `council_failed` and `plan_invalid` statuses never buildable

---

## 4. Subprocess Safety Contract

- Never `shell=True`
- Never `import builder` in `panel.py`
- argv-list only: `[python_exe, builder_path, command, ...validated_args]`
- `python_exe`: `.venv\Scripts\python.exe` if exists; else `sys.executable`
- Windows: `creationflags=subprocess.CREATE_NEW_PROCESS_GROUP`
- Single-flight: `threading.Lock()` + `_active_job` dict; 409 if set
- Collision guard: if `datetime.now().strftime("%Y%m%d_%H%M%S")` == recent job_id, sleep 1s
- Job output to `STATE_DIR/<run_id>/panel_job.log`

---

## 5. Artifact Allowlist

Exact names (case-sensitive):
```
FINAL_PLAN.md
COUNCIL_FAILURE.md
GROK_GRADE.md
plan_codex.md
plan_claude.md
plan_grok.md
plan_ollama.md
events.jsonl
verification.json
local_execution.md
escalation_codex.md
escalation_claude.md
```

Validation:
1. Name in allowlist (case-sensitive)
2. Name after URL-decode contains no `/`, `\`, or `:`
3. `str((state_root / run_id / name).resolve()).startswith(str(state_root.resolve()))`
4. File size ≤ 512 KB (413 if exceeded)
5. `PLAN_MANIFEST.json` served only via `/api/runs/<id>` filtered endpoint; never via artifact route

---

## 6. React Component Interface Contract

```
App
  ├─ Sidebar (run list, refresh button)
  │   └─ RunRow (run_id, status badge, task preview, onClick → select)
  ├─ MainPanel
  │   ├─ RunHeader (status, created_at, selected_lead, task, plan_id)
  │   ├─ CommandPanel (cost warning always visible, PlanForm, BuildForm)
  │   ├─ CommandStream (event feed)
  │   │   └─ WorkerBadges (one per seen worker, derived from events)
  │   ├─ ArtifactViewer (<pre>{content}</pre> via JSX expression, no innerHTML)
  │   └─ GrokGrade (score from grade event, verdict from grade event)
  └─ MobileNav (hamburger → slide-in run list, role="dialog", focus trap)
```

**State management:** `useState`/`useEffect` only. No Redux, no Zustand, no React Query.

**XSS prevention (enforced at code review):**
- Artifacts: `<pre>{content}</pre>` — JSX expression (auto-escaped)
- NO `dangerouslySetInnerHTML` anywhere
- NO `innerHTML` assignment anywhere
- Artifact content rendered as text only; no markdown parsing

**API client:** `ui/src/api.js` exports: `getRuns()`, `getRun(id)`, `getEvents(id, after)`, `getArtifact(id, name)`, `getJobCurrent()`, `postPlan(body)`, `postBuild(body)`, `deleteJob()`

---

## 7. Handoff Record Format

Path: `G:\codex\ai_builder_foreman\.builder_state\panel_react_build\handoff_<WORKER>_<PACKET>.json`

```json
{
  "worker": "claude|codex|qwen|grok",
  "packet": "P0|P1A|P1B|P1C|P2A|P2C|P3C|P4C|P5C|P6C|P7C|P8|P9|P10|P11",
  "completed_at": "2026-08-11T20:00:00",
  "completed_work": ["..."],
  "changed_files": ["paths relative to repo root"],
  "relied_on_contract": ["event-contract-v1", "api-contract-v1", "plan-approval-v1"],
  "verification_commands_run": ["exact command strings"],
  "verification_results": [
    {"command": "...", "exit_code": 0, "passed": true, "output_excerpt": "..."}
  ],
  "blockers": [
    {"description": "...", "evidence": "...", "escalate_to": "claude|codex|human"}
  ],
  "next_worker_notes": ["what the receiving worker must know"]
}
```

**Invariant:** A packet is not complete until its handoff record is written.  
**Invariant:** No dependent packet begins without reading the predecessor's handoff record.

---

## 8. Responsive Breakpoints

| Viewport | Layout |
|---|---|
| ≥1280px (desktop) | 280px sidebar + flex-grow main; event stream and artifact viewer side-by-side |
| 768–1279px (tablet) | 200px sidebar + single-column main |
| ≤767px (mobile) | Sidebar hidden; hamburger + slide-in overlay; full-width forms |

Minimum tap target: 44×44px. WCAG AA color contrast for all status badges.

---

*Version 1 — frozen 2026-08-11. Amendments require planning lead (Claude) approval in writing.*
