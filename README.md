# AI Builder Foreman — Starter

This is a lightweight, local-first orchestration scaffold.

## What it does

- Default planning council: Codex + Grok + local Ollama/Qwen
- Codex is the foreman and integration owner
- Local Qwen gets the heavy-work first pass once its editing harness is verified
- Grok is the fast cloud build worker and a separate fresh Grok process is the final grader
- Claude is an on-demand, bounded architecture consultant—not a default worker or blocker
- All run artifacts are saved under `.builder_state/`

## Requirements

Install/authenticate these on the same machine/environment:

- Ollama
- Codex CLI
- Claude Code
- Grok Build CLI
- Python 3.10+

Use WSL if that is where your projects and CLIs live.

Official CLIs support headless/script use:
- Claude Code: `claude -p "..."`
- Grok Build: `grok -p "..."`
- Ollama: local HTTP API
- Codex: `codex exec ...` (verify with `codex --help` on your installed version)

## 1. Pick a local model

`config.json` defaults to:

    qwen2.5-coder:3b

Pull it:

    ollama pull qwen2.5-coder:3b

If you use a different model, edit `workers.ollama.model`.

## 2. Verify each worker manually

Run:

    ollama list
    codex --help
    claude --version
    grok version

Make sure each works BEFORE using the foreman.

## 3. Configure Codex access

The foreman intentionally does NOT force dangerous Codex flags from Python.
Configure Codex's approval/sandbox mode in Codex itself.

If you choose Full Access, understand that Codex can run commands with broad machine/network access. Keep project repos backed up in Git.

## 4. Configure project checks

Edit `config.json`:

    "verify_commands": [
      "npm test",
      "npm run build"
    ]

Examples:

Node:
    ["npm test", "npm run build"]

Python:
    ["pytest -q"]

Mixed:
    ["npm test", "npm run build", "pytest -q"]

Only add commands your project actually has.

## 5. Add project rules

Inside each repo create:

    .builder/RULES.md

Copy `prompts/DEFAULT_RULES.md` as a starting point, then add project-specific architecture and constraints.

## 6. Use it

From this folder:

    python builder.py plan "add user profiles" --repo /path/to/project --lead claude

    python builder.py build "add user profiles" --repo /path/to/project --lead auto

    python builder.py build --from-plan --repo /path/to/project

    python builder.py build --from-plan --plan-id <plan-uuid> --repo /path/to/project

    python builder.py fix "login button does nothing" --repo /path/to/project

    python builder.py debug "app crashes after upload" --repo /path/to/project

    python builder.py review "grade current state" --repo /path/to/project

### Choose a planning lead

The default planning council includes Codex, Grok, and local Ollama/Qwen. Claude is
not auto-dispatched. `--lead` chooses the planning decision-maker; Codex remains the
foreman and integration owner.

- `--lead codex`, `--lead ollama`, or `--lead grok` honors your explicit choice.
- `--lead auto` uses the active council's recorded `LEAD_RECOMMENDATION` votes. A tie or missing votes
  resolves to local Ollama/Qwen to preserve the local-first policy.
- `plan` saves `PLAN_MANIFEST.json` with a plan UUID, timestamp, canonical repository path and
  fingerprint, requested/selected lead, every council output, and the final plan. The individual
  plan files remain beside it for direct inspection.
- `build --from-plan` loads the latest saved plan only when its repository path and fingerprint
  match `--repo`, then marks it approved. Use `--plan-id <plan-uuid>` to select one exact plan.

For Windows, use the dedicated foreman virtual environment once created:

    .\.venv\Scripts\python.exe builder.py plan "add user profiles" --repo C:\path\to\project --lead auto

The idea is that YOUR command stays short. The foreman carries the long standing instructions.

## Local Qwen tool adapter

`local_qwen_adapter.py` is the local-only fallback for Qwen models that return a
tool request as JSON text instead of invoking a harness tool natively. It turns
one request at a time into constrained repository actions and records every model
response, policy rejection, command result, and terminal state in JSONL.

It permits only:

- reading/listing paths inside the named repository;
- exact-match edits to existing repository files; and
- the disposable-proof commands `npm test`, `npm run test:edge`, `npm run test:all`,
  plus read-only Git status/diff commands.

It blocks path escapes, arbitrary shell syntax, non-allowlisted commands, and an
attempt to finish before a real `npm run test:all` exit code of zero.

Example:

    .\.venv\Scripts\python.exe local_qwen_adapter.py --repo C:\path\to\disposable-repo --task "Read TASK_PACKET.md and complete the local proof."

The adapter is a safety and observability layer, not a claim that a small local
model can complete every multi-step task. Keep Cloud Lock on until the model has
passed the required read → edit → command → test → repair proof.

## Verified local work queue

`MASTER_BUILD_CHARTER_v1_1.md` is the governing AI-software-factory framework
for every provider and project. It requires a product blueprint, dependency-led
build order, isolated workspaces, evidence gates, Git savepoints, protected-action
approval, UI quality, the house stack, and the reusable AI Builder Registry.

`verified_packet_queue.py` dispatches local packets consecutively without asking
for the next task, but only when each prior packet independently verifies. Every
queue packet binds to the exact approved plan, repository fingerprint,
shared-contract version, and Master Build Charter version. Ownership cannot
overlap, and destructive requests stop for explicit approval. The local policy
is in `LOCAL_WORKER_POLICY.md`.

    .\.venv\Scripts\python.exe verified_packet_queue.py --repo C:\path\to\repo --plan-id <approved-plan-id> --packets packets\qwen_guided_tag_repair_v1.json

## Cloud Lock

`config.json` starts in `cloud_spend_mode: "conserve"` with `cloud_lock: true`.
This is enforced in the backend: Codex, Claude, and Grok calls are rejected before
their provider command is launched. Set `cloud_lock` to `false` only after the local
Qwen harness has passed a real read, edit, command, test, and repair proof on a
disposable repository.
