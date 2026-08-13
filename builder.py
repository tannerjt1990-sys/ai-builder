
#!/usr/bin/env python3
"""
AI Builder Foreman - starter orchestrator
Python stdlib only.

Core flow:
1) PLAN: Codex + Claude + Grok + Ollama independently analyze the task.
2) SYNTHESIZE: Local Ollama/Qwen turns council outputs into one executable plan.
3) EXECUTE: Local Ollama/Qwen gets first shot at work packets.
4) ESCALATE: Codex/Claude handle blocked/hard tasks.
5) VERIFY: Run configured local test/build commands.
6) GRADE: Grok independently grades final state.
7) REPAIR: Feed failed grading items back to local worker first, then escalate.
"""

import argparse
import concurrent.futures
import datetime as dt
import hashlib
import json
import os
import re
import shlex
import subprocess
import sys
import tempfile
import urllib.request
import uuid
from collections import Counter
from pathlib import Path

from governance import MASTER_BUILD_CHARTER_VERSION
from local_qwen_adapter import TaskPacket
from verified_packet_queue import VerifiedPacketQueue

HERE = Path(__file__).resolve().parent
CONFIG = HERE / "config.json"
STATE_DIR = HERE / ".builder_state"
STATE_DIR.mkdir(exist_ok=True)
WORKERS = ("codex", "claude", "grok", "ollama")
DEFAULT_COUNCIL = ("codex", "grok", "ollama")
LEADS = (*DEFAULT_COUNCIL, "auto")
SHARED_CONTRACT_VERSION = "1.0.0"
SHARED_CONTRACT_FILE = "SHARED_CONTRACT_v1.json"
MASTER_BUILD_CHARTER_FILE = "MASTER_BUILD_CHARTER_v1_2.md"

LEAD_ALIASES = {
    "qwen": "ollama",
    "local-qwen": "ollama",
    "local_qwen": "ollama",
    "local": "ollama",
}

def load_config():
    with CONFIG.open("r", encoding="utf-8") as f:
        return json.load(f)

def read_file(path):
    return Path(path).read_text(encoding="utf-8")

def write_file(path, text):
    p = Path(path)
    p.parent.mkdir(parents=True, exist_ok=True)
    p.write_text(text, encoding="utf-8")

def write_json(path, data):
    write_file(path, json.dumps(data, indent=2, sort_keys=True) + "\n")

def read_json(path):
    with Path(path).open("r", encoding="utf-8") as f:
        return json.load(f)

RUN_ID_PATTERN = re.compile(r"^[A-Za-z0-9_-]{1,80}$")
PANEL_JOB_LOG_NAME = "panel_job.log"
RUN_ID_COMMANDS = frozenset({"plan", "build", "review"})


def is_valid_run_id(run_id):
    """Return True when run_id matches panel-contract-v1.2 durable identity format."""
    return isinstance(run_id, str) and bool(RUN_ID_PATTERN.fullmatch(run_id))


def generate_run_id():
    return dt.datetime.now().strftime("%Y%m%d_%H%M%S")


def prepare_run_directory(run_id):
    """Create or accept STATE_DIR/<run_id> for a new CLI run.

    Reuse is allowed only when the directory is empty or contains only the
    panel launch log (panel_job.log). Any other preexisting content is a hard
    collision and must not be overwritten.
    """
    if not is_valid_run_id(run_id):
        raise ValueError(
            f"invalid run id {run_id!r}: must match ^[A-Za-z0-9_-]{{1,80}}$"
        )
    path = STATE_DIR / run_id
    if path.exists():
        if not path.is_dir():
            raise FileExistsError(
                f"run id collision: {run_id} exists and is not a directory"
            )
        entries = list(path.iterdir())
        if not entries:
            return path
        if (
            len(entries) == 1
            and entries[0].name == PANEL_JOB_LOG_NAME
            and entries[0].is_file()
        ):
            return path
        raise FileExistsError(
            f"run id collision: {run_id} already has builder or non-panel artifacts"
        )
    path.mkdir(parents=True, exist_ok=True)
    return path


def resolve_run_id(requested=None):
    """Return a usable durable run id, generating one when none is supplied."""
    run_id = requested if requested is not None else generate_run_id()
    prepare_run_directory(run_id)
    return run_id


def event_log_path(run_id):
    return STATE_DIR / run_id / "events.jsonl"

def emit_event(run_id, phase, worker, status, message, event_type="status", **extra):
    """Append one durable, UI-consumable fact about a foreman job."""
    event = {
        "time": dt.datetime.now().isoformat(timespec="seconds"),
        "job_id": run_id,
        "type": event_type,
        "phase": phase,
        "worker": worker,
        "status": status,
        "message": message,
    }
    event.update({key: value for key, value in extra.items() if value is not None})
    path = event_log_path(run_id)
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("a", encoding="utf-8", newline="\n") as f:
        f.write(json.dumps(event, ensure_ascii=False) + "\n")
    return event

def output_excerpt(output, limit=700):
    """Use real worker text in the chat stream without making the stream a raw-log dump."""
    text = re.sub(r"^WORKER=[^\n]+\nEXIT=\d+\s*", "", output.strip(), flags=re.IGNORECASE)
    text = " ".join(text.split())
    if len(text) > limit:
        return text[:limit] + "…"
    return text

def repo_identity(repo):
    """Stable identifier that binds a saved plan to one canonical repository path."""
    return hashlib.sha256(str(Path(repo).resolve()).encode("utf-8")).hexdigest()

def run_cmd(argv, cwd, timeout=1800, input_text=None):
    proc = subprocess.run(
        argv, cwd=cwd, text=True,
        input=input_text,
        stdout=subprocess.PIPE, stderr=subprocess.STDOUT,
        timeout=timeout,
        encoding="utf-8",
        errors="replace",
    )
    return proc.returncode, proc.stdout

def render_cmd(template, prompt, cwd, prompt_file=None, output_file=None):
    out = []
    for part in template:
        part = (
            part.replace("{prompt}", prompt)
            .replace("{prompt_file}", str(prompt_file or ""))
            .replace("{output_file}", str(output_file or ""))
            .replace("{cwd}", str(cwd))
        )
        out.append(part)
    return out

def call_cli(name, prompt, cwd, config):
    spec = config["workers"][name]
    if not spec.get("enabled", True):
        return f"[{name} disabled]"
    template = spec["command"]
    prompt_file = None
    output_file = None
    input_text = None
    try:
        if "{prompt_file}" in template:
            with tempfile.NamedTemporaryFile(
                mode="w",
                encoding="utf-8",
                suffix=".prompt.txt",
                prefix=f"{name}_",
                dir=STATE_DIR,
                delete=False,
            ) as f:
                f.write(prompt)
                prompt_file = Path(f.name)
        elif spec.get("input_mode") == "stdin":
            input_text = prompt

        if "{output_file}" in template:
            with tempfile.NamedTemporaryFile(
                mode="w",
                encoding="utf-8",
                suffix=".response.txt",
                prefix=f"{name}_",
                dir=STATE_DIR,
                delete=False,
            ) as f:
                output_file = Path(f.name)

        cmd = render_cmd(template, prompt, cwd, prompt_file, output_file)
        code, out = run_cmd(
            cmd,
            cwd,
            timeout=spec.get("timeout_seconds", 1800),
            input_text=input_text,
        )
        reported_output = out
        if output_file and output_file.exists():
            final_message = output_file.read_text(encoding="utf-8", errors="replace").strip()
            if final_message:
                reported_output = final_message
        return f"WORKER={name}\nEXIT={code}\n\n{reported_output}"
    except FileNotFoundError:
        cmd = render_cmd(template, prompt, cwd, prompt_file, output_file)
        return f"WORKER={name}\nERROR: command not found: {cmd[0]}"
    except subprocess.TimeoutExpired:
        return f"WORKER={name}\nERROR: timed out"
    finally:
        if prompt_file:
            prompt_file.unlink(missing_ok=True)
        if output_file:
            output_file.unlink(missing_ok=True)

def call_ollama(prompt, cwd, config):
    spec = config["workers"]["ollama"]
    model = spec["model"]
    base = spec.get("base_url", "http://127.0.0.1:11434")
    body = json.dumps({
        "model": model,
        "prompt": prompt,
        "stream": False,
        "options": spec.get("options", {})
    }).encode("utf-8")
    req = urllib.request.Request(
        base.rstrip("/") + "/api/generate",
        data=body,
        headers={"Content-Type": "application/json"}
    )
    try:
        with urllib.request.urlopen(req, timeout=spec.get("timeout_seconds", 1800)) as r:
            data = json.loads(r.read().decode("utf-8"))
        return data.get("response", "")
    except Exception as e:
        return f"WORKER=ollama\nERROR: {type(e).__name__}: {e}"

def worker_call(name, prompt, cwd, config):
    if config.get("policy", {}).get("cloud_lock", False) and name != "ollama":
        return f"WORKER={name}\nERROR: Cloud Lock is enabled; provider dispatch is physically disabled."
    if name == "ollama":
        return call_ollama(prompt, cwd, config)
    return call_cli(name, prompt, cwd, config)

def normalize_lead(value):
    normalized = value.strip().lower().replace(" ", "-")
    normalized = LEAD_ALIASES.get(normalized, normalized)
    if normalized not in WORKERS:
        raise ValueError(f"Unknown lead: {value}. Choose one of: {', '.join(LEADS)}")
    return normalized

def council_lead_votes(outputs):
    """Read the single required LEAD_RECOMMENDATION line from each council reply."""
    votes = []
    pattern = re.compile(
        r"^\s*(?:LEAD_RECOMMENDATION|RECOMMENDED_LEAD|RECOMMENDED LEAD)\s*:\s*"
        r"(codex|claude|grok|ollama|qwen|local[-_ ]qwen|local)\b",
        re.IGNORECASE | re.MULTILINE,
    )
    for worker, output in outputs.items():
        match = pattern.search(output)
        if not match:
            continue
        try:
            votes.append(normalize_lead(match.group(1)))
        except ValueError:
            continue
    return votes

def worker_failure(output):
    """Return a single worker's failure reason, or None for a usable response."""
    output = output.strip()
    if not output:
        return "no response"
    if output.upper().startswith("ERROR:") or re.match(r"^WORKER=[^\n]+\nERROR:", output, re.IGNORECASE):
        return output[-500:]
    if re.search(r"^EXIT=(?!0(?:\s|$))\d+", output, re.MULTILINE):
        return output[-500:]
    if output.lower() in {"none", "null"}:
        return "empty response"
    return None

def council_failures(outputs, required_workers=WORKERS):
    """Return worker-specific reasons why a plan council is not trustworthy."""
    failures = {}
    for worker in required_workers:
        reason = worker_failure(outputs.get(worker, ""))
        if reason:
            failures[worker] = reason
    return failures

def final_plan_is_substantive(plan_text):
    """Reject templated headings with no executable content before they can be approved."""
    required = (
        "product blueprint",
        "architecture decision",
        "task dependency map",
        "task packets",
        "verification plan",
        "escalation map",
        "definition of done",
    )
    normalized = plan_text.lower()
    return len(plan_text.strip()) >= 500 and all(section in normalized for section in required)

def parse_json_object(text):
    """Parse a JSON object returned by a planning lead, allowing a fenced response."""
    cleaned = re.sub(r"^WORKER=[^\n]+\nEXIT=\d+\s*", "", text.strip(), flags=re.IGNORECASE)
    if cleaned.startswith("```"):
        cleaned = re.sub(r"^```(?:json)?\s*", "", cleaned, flags=re.IGNORECASE)
        cleaned = re.sub(r"\s*```$", "", cleaned)
    value = json.loads(cleaned)
    if not isinstance(value, dict):
        raise ValueError("contract response must be a JSON object")
    return value

def validate_shared_contract(contract, plan_id, repo):
    """Return a validation error, or None when the frozen contract is usable."""
    required = {
        "schema_version", "contract_version", "contract_status", "plan_id", "repo_id",
        "event_schema", "command_schema", "approval_schema", "worker_roles",
        "task_packet_requirements", "handoff_required_fields",
        "master_build_charter_version", "quality_gates", "product_blueprint_requirements",
        "dependency_graph_requirements", "git_checkpoint_policy",
    }
    missing = sorted(required.difference(contract))
    if missing:
        return "missing required fields: " + ", ".join(missing)
    if contract["schema_version"] != 1:
        return "schema_version must be 1"
    if contract["contract_version"] != SHARED_CONTRACT_VERSION:
        return f"contract_version must be {SHARED_CONTRACT_VERSION}"
    if contract["contract_status"] != "frozen":
        return "contract_status must be frozen"
    if contract["master_build_charter_version"] != MASTER_BUILD_CHARTER_VERSION:
        return f"master_build_charter_version must be {MASTER_BUILD_CHARTER_VERSION}"
    if contract["plan_id"] != plan_id:
        return "plan_id does not match this saved plan"
    if contract["repo_id"] != repo_identity(repo):
        return "repo_id does not match this repository"
    if not isinstance(contract["event_schema"], dict) or not contract["event_schema"].get("required_fields"):
        return "event_schema.required_fields is required"
    if not isinstance(contract["command_schema"], dict) or not contract["command_schema"].get("commands"):
        return "command_schema.commands is required"
    if not isinstance(contract["approval_schema"], dict):
        return "approval_schema must be an object"
    for name in ("product_blueprint_requirements", "dependency_graph_requirements", "git_checkpoint_policy"):
        if not isinstance(contract[name], list) or not contract[name]:
            return f"{name} must be a non-empty list"
    quality_gates = contract["quality_gates"]
    if not isinstance(quality_gates, dict):
        return "quality_gates must be an object"
    for gate in ("acceptance_criteria", "independent_verification", "protected_actions", "ui_quality"):
        if not quality_gates.get(gate):
            return f"quality_gates.{gate} is required"
    if not isinstance(contract["worker_roles"], dict) or not set(WORKERS).issubset(contract["worker_roles"]):
        return "worker_roles must name every worker"
    packet_fields = contract["task_packet_requirements"]
    required_packet_fields = {"contract_version", "charter_version", "plan_id", "repo_id", "workspace", "git_checkpoint", "acceptance_criteria", "verification"}
    if not isinstance(packet_fields, list) or not required_packet_fields.issubset(packet_fields):
        return "task packets must cite contract, charter, plan, repository, acceptance criteria, and verification"
    if not isinstance(contract["handoff_required_fields"], list) or len(contract["handoff_required_fields"]) < 5:
        return "handoff_required_fields must record the full checkpoint handoff"
    return None

def final_plan_references_contract(plan_text, contract_version):
    marker = re.escape(contract_version)
    return bool(re.search(rf"CONTRACT(?:_|\s+)VERSION\s*:\s*{marker}\b", plan_text, re.IGNORECASE))

def final_plan_references_charter(plan_text, charter_version):
    marker = re.escape(charter_version)
    return bool(re.search(rf"CHARTER(?:_|\s+)VERSION\s*:\s*{marker}\b", plan_text, re.IGNORECASE))

def truncate_for_synthesis(text, max_chars):
    if len(text) <= max_chars:
        return text
    return text[:max_chars] + f"\n\n[Truncated after {max_chars} characters for local context safety.]"

def select_lead(requested_lead, council_outputs):
    """Use the user's explicit choice, or the council's majority vote for auto."""
    if requested_lead != "auto":
        return normalize_lead(requested_lead), []

    votes = [vote for vote in council_lead_votes(council_outputs) if vote in DEFAULT_COUNCIL]
    if not votes:
        # The local-first policy is the documented, deterministic fallback.
        return "ollama", votes
    counts = Counter(votes)
    highest = max(counts.values())
    tied = {lead for lead, count in counts.items() if count == highest}
    # A tied council preserves the local-first policy instead of silently choosing a cloud worker.
    for lead in ("ollama", "codex", "grok"):
        if lead in tied:
            return lead, votes
    raise RuntimeError("Unable to select a planning lead.")

def council_workers(config):
    """Claude is an on-demand consultant, not a default council blocker."""
    configured = config.get("policy", {}).get("default_council_workers", DEFAULT_COUNCIL)
    workers = tuple(worker for worker in configured if worker in WORKERS and worker != "claude")
    return workers or DEFAULT_COUNCIL

def plan_manifest_path(run_id):
    return STATE_DIR / run_id / "PLAN_MANIFEST.json"

def find_latest_plan(repo, plan_id=None):
    """Return a plan bound to this exact repository, or raise a clear error."""
    resolved_repo = str(Path(repo).resolve())
    expected_repo_id = repo_identity(repo)
    candidates = []
    if STATE_DIR.exists():
        for run_dir in STATE_DIR.iterdir():
            manifest_path = run_dir / "PLAN_MANIFEST.json"
            plan_path = run_dir / "FINAL_PLAN.md"
            if not run_dir.is_dir() or not manifest_path.exists() or not plan_path.exists():
                continue
            try:
                manifest = read_json(manifest_path)
            except (OSError, json.JSONDecodeError):
                continue
            same_repo = manifest.get("repo") == resolved_repo
            same_identity = manifest.get("repo_id", expected_repo_id) == expected_repo_id
            requested_plan = plan_id is None or manifest.get("plan_id") == plan_id
            if same_repo and same_identity and requested_plan and manifest.get("status") in {"planned", "approved"}:
                candidates.append((run_dir, manifest, plan_path.read_text(encoding="utf-8")))
    if not candidates:
        selection = f" with plan ID {plan_id}" if plan_id else ""
        raise FileNotFoundError(
            f"No saved plan{selection} found for {resolved_repo}. "
            f"Run `builder.py plan \"...\" --repo {resolved_repo}` first."
        )
    return max(candidates, key=lambda item: item[0].name)

def approve_plan(run_id):
    manifest_path = plan_manifest_path(run_id)
    manifest = read_json(manifest_path)
    manifest["status"] = "approved"
    manifest["approved_at"] = dt.datetime.now().isoformat(timespec="seconds")
    write_json(manifest_path, manifest)
    return manifest

def gather_repo_snapshot(repo):
    # Fast, local, cheap context. No model call.
    allowed_ext = {
        ".py",".js",".jsx",".ts",".tsx",".json",".toml",".yaml",".yml",".md",
        ".html",".css",".scss",".sql",".sh",".ps1",".go",".rs",".java",".kt"
    }
    skip = {".git","node_modules",".next","dist","build",".venv","venv","target","__pycache__"}
    rows = []
    for p in repo.rglob("*"):
        if any(part in skip for part in p.parts):
            continue
        if p.is_file() and (p.suffix.lower() in allowed_ext or p.name in {"Dockerfile","Makefile"}):
            try:
                size = p.stat().st_size
            except OSError:
                continue
            if size <= 500_000:
                rows.append(str(p.relative_to(repo)))
        if len(rows) >= 800:
            break
    return "\n".join(rows)

def project_rules(repo, config):
    p = repo / config["project"]["rules_file"]
    if p.exists():
        return p.read_text(encoding="utf-8")
    return read_file(HERE / "prompts" / "DEFAULT_RULES.md")

def make_context(task, repo, config):
    return f"""
USER TASK:
{task}

PROJECT ROOT:
{repo}

PROJECT RULES:
{project_rules(repo, config)}

REPOSITORY FILE MAP:
{gather_repo_snapshot(repo)}
""".strip()

def plan(task, repo, config, run_id, requested_lead="auto"):
    run_dir = STATE_DIR / run_id
    run_dir.mkdir(parents=True, exist_ok=True)
    emit_event(run_id, "planning", "foreman", "started", "Planning council started.")
    base = read_file(HERE / "prompts" / "PLAN_COUNCIL.md") + "\n\n" + make_context(task, repo, config)

    names = list(council_workers(config))
    outputs = {}
    with concurrent.futures.ThreadPoolExecutor(max_workers=4) as ex:
        futures = {}
        for n in names:
            emit_event(run_id, "planning", n, "started", "Planning request sent.")
            futures[ex.submit(worker_call, n, base, repo, config)] = n
        for fut in concurrent.futures.as_completed(futures):
            n = futures[fut]
            try:
                outputs[n] = fut.result()
            except Exception as e:
                outputs[n] = f"ERROR: {e}"
            failure = worker_failure(outputs[n])
            status = "failed" if failure else "completed"
            emit_event(
                run_id,
                "planning",
                n,
                status,
                output_excerpt(outputs[n]),
                "message",
                artifact=f"plan_{n}.md",
            )
    for n, out in outputs.items():
        write_file(run_dir / f"plan_{n}.md", out)

    failures = council_failures(outputs, names)
    if failures:
        failure_text = "COUNCIL FAILED: " + "; ".join(
            f"{worker}: {reason}" for worker, reason in failures.items()
        )
        write_file(run_dir / "COUNCIL_FAILURE.md", failure_text + "\n")
        emit_event(run_id, "planning", "foreman", "failed", failure_text)
        write_json(plan_manifest_path(run_id), {
            "schema_version": 1,
            "status": "council_failed",
            "run_id": run_id,
            "plan_id": str(uuid.uuid4()),
            "created_at": dt.datetime.now().isoformat(timespec="seconds"),
            "repo": str(repo.resolve()),
            "repo_id": repo_identity(repo),
            "task": task,
            "requested_lead": requested_lead,
            "council_members": names,
            "council_output_files": {name: f"plan_{name}.md" for name in names},
            "council_outputs": outputs,
            "council_failures": failures,
            "event_log_file": "events.jsonl",
        })
        return failure_text, outputs, None

    max_chars = config.get("policy", {}).get("max_council_output_chars_per_worker", 6000)
    joined = "\n\n".join(
        f"## {n.upper()} PLAN\n{truncate_for_synthesis(outputs[n], max_chars)}" for n in names
    )
    selected_lead, votes = select_lead(requested_lead, outputs)
    plan_id = str(uuid.uuid4())

    contract_prompt = read_file(HERE / "prompts" / "FREEZE_SHARED_CONTRACT.md")
    contract_prompt += (
        f"\n\nPLAN ID: {plan_id}\nCONTRACT VERSION: {SHARED_CONTRACT_VERSION}\n"
        f"MASTER BUILD CHARTER VERSION: {MASTER_BUILD_CHARTER_VERSION}\n\n"
        + make_context(task, repo, config) + "\n\n" + joined
    )
    emit_event(run_id, "contract", selected_lead, "started", "Freezing the shared worker contract.")
    raw_contract = worker_call(selected_lead, contract_prompt, repo, config)
    try:
        shared_contract = parse_json_object(raw_contract)
        contract_error = validate_shared_contract(shared_contract, plan_id, repo)
    except (ValueError, json.JSONDecodeError) as exc:
        shared_contract = None
        contract_error = str(exc)
    if contract_error:
        write_file(run_dir / "CONTRACT_FAILURE.md", raw_contract + f"\n\nVALIDATION ERROR: {contract_error}\n")
        emit_event(run_id, "contract", selected_lead, "failed", f"Shared contract rejected: {contract_error}")
        write_json(plan_manifest_path(run_id), {
            "schema_version": 1,
            "status": "contract_invalid",
            "run_id": run_id,
            "plan_id": plan_id,
            "created_at": dt.datetime.now().isoformat(timespec="seconds"),
            "repo": str(repo.resolve()),
            "repo_id": repo_identity(repo),
            "task": task,
            "requested_lead": requested_lead,
            "selected_lead": selected_lead,
            "council_lead_votes": votes,
            "council_members": names,
            "council_output_files": {name: f"plan_{name}.md" for name in names},
            "council_outputs": outputs,
            "contract_failure_file": "CONTRACT_FAILURE.md",
            "event_log_file": "events.jsonl",
        })
        return f"CONTRACT INVALID: {contract_error}", outputs, None

    write_json(run_dir / SHARED_CONTRACT_FILE, shared_contract)
    emit_event(
        run_id,
        "contract",
        selected_lead,
        "completed",
        f"Shared contract {SHARED_CONTRACT_VERSION} frozen.",
        "checkpoint",
        artifact=SHARED_CONTRACT_FILE,
        contract_version=SHARED_CONTRACT_VERSION,
    )

    synthesis_prompt = read_file(HERE / "prompts" / "SYNTHESIZE.md")
    synthesis_prompt += (
        f"\n\nPLANNING LEAD: {selected_lead.upper()}\n"
        "You are the user-selected planning lead. Make the final call; do not defer it to another worker."
        f"\n\nFROZEN SHARED CONTRACT VERSION: {SHARED_CONTRACT_VERSION}\n"
        f"Every task packet must include `CONTRACT_VERSION: {SHARED_CONTRACT_VERSION}`."
        f"\nMASTER BUILD CHARTER VERSION: {MASTER_BUILD_CHARTER_VERSION}\n"
        "Every task packet must satisfy the Master Build Charter; provider choice never relaxes it."
        "\n\nFROZEN CONTRACT:\n" + json.dumps(shared_contract, indent=2)
        + "\n\n" + make_context(task, repo, config) + "\n\n" + joined
    )
    emit_event(run_id, "planning", selected_lead, "started", "Synthesizing the council plan.")
    final_plan = worker_call(selected_lead, synthesis_prompt, repo, config)
    final_plan_valid = (
        final_plan_is_substantive(final_plan)
        and final_plan_references_contract(final_plan, SHARED_CONTRACT_VERSION)
        and final_plan_references_charter(final_plan, MASTER_BUILD_CHARTER_VERSION)
    )

    write_file(run_dir / "FINAL_PLAN.md", final_plan)
    emit_event(
        run_id,
        "planning",
        selected_lead,
        "completed" if final_plan_valid else "failed",
        "Final plan saved." if final_plan_valid else "Selected lead omitted the required contract or charter reference.",
        "message",
        artifact="FINAL_PLAN.md",
    )
    write_json(plan_manifest_path(run_id), {
        "schema_version": 1,
        "status": "planned" if final_plan_valid else "plan_invalid",
        "run_id": run_id,
        "plan_id": plan_id,
        "created_at": dt.datetime.now().isoformat(timespec="seconds"),
        "repo": str(repo.resolve()),
        "repo_id": repo_identity(repo),
        "task": task,
        "requested_lead": requested_lead,
        "selected_lead": selected_lead,
        "council_lead_votes": votes,
        "council_members": names,
        "council_output_files": {name: f"plan_{name}.md" for name in names},
        "council_outputs": outputs,
        "shared_contract_file": SHARED_CONTRACT_FILE,
        "shared_contract_version": SHARED_CONTRACT_VERSION,
        "master_build_charter_file": MASTER_BUILD_CHARTER_FILE,
        "master_build_charter_version": MASTER_BUILD_CHARTER_VERSION,
        "shared_contract": shared_contract,
        "final_plan_file": "FINAL_PLAN.md",
        "final_plan": final_plan,
        "final_plan_valid": final_plan_valid,
        "event_log_file": "events.jsonl",
    })
    if not final_plan_valid:
        emit_event(run_id, "planning", "foreman", "failed", "Plan validation failed.")
        return (
            "PLAN INVALID: The selected lead returned a non-substantive plan or omitted the required contract or charter reference. "
            f"Inspect {run_dir / 'FINAL_PLAN.md'} and run another planning attempt.",
            outputs,
            None,
        )
    emit_event(run_id, "planning", "foreman", "completed", "Final plan is ready for approval.")
    return final_plan, outputs, selected_lead

def finalize_contract_invalid_plan(repo, config, plan_id):
    """Recover a run that has four saved council outputs but hit a transport-only contract parse failure."""
    candidates = []
    for manifest_path in STATE_DIR.glob("*/PLAN_MANIFEST.json"):
        try:
            manifest = read_json(manifest_path)
        except (OSError, json.JSONDecodeError):
            continue
        if (
            manifest.get("plan_id") == plan_id
            and manifest.get("repo") == str(repo.resolve())
            and manifest.get("repo_id") == repo_identity(repo)
        ):
            candidates.append((manifest_path.parent, manifest))
    if len(candidates) != 1:
        raise FileNotFoundError("No unique saved plan matches this plan ID and repository.")
    run_dir, manifest = candidates[0]
    if manifest.get("status") != "contract_invalid":
        raise ValueError("Only a contract_invalid plan can be finalized with this recovery command.")
    failure_file = run_dir / manifest.get("contract_failure_file", "CONTRACT_FAILURE.md")
    raw_contract = failure_file.read_text(encoding="utf-8").split("\n\nVALIDATION ERROR:", 1)[0]
    shared_contract = parse_json_object(raw_contract)
    contract_error = validate_shared_contract(shared_contract, plan_id, repo)
    if contract_error:
        raise ValueError(f"Saved shared contract is still invalid: {contract_error}")

    write_json(run_dir / SHARED_CONTRACT_FILE, shared_contract)
    lead = manifest["selected_lead"]
    emit_event(
        manifest["run_id"], "contract", lead, "completed",
        f"Recovered and froze shared contract {SHARED_CONTRACT_VERSION}.", "checkpoint",
        artifact=SHARED_CONTRACT_FILE, contract_version=SHARED_CONTRACT_VERSION,
    )
    outputs = manifest["council_outputs"]
    max_chars = config.get("policy", {}).get("max_council_output_chars_per_worker", 6000)
    joined = "\n\n".join(
        f"## {name.upper()} PLAN\n{truncate_for_synthesis(outputs[name], max_chars)}" for name in WORKERS
    )
    synthesis_prompt = read_file(HERE / "prompts" / "SYNTHESIZE.md")
    synthesis_prompt += (
        f"\n\nPLANNING LEAD: {lead.upper()}\n"
        "You are the user-selected planning lead. Make the final call; do not defer it to another worker."
        f"\n\nFROZEN SHARED CONTRACT VERSION: {SHARED_CONTRACT_VERSION}\n"
        f"Every task packet must include `CONTRACT_VERSION: {SHARED_CONTRACT_VERSION}`."
        f"\nMASTER BUILD CHARTER VERSION: {MASTER_BUILD_CHARTER_VERSION}\n"
        "Every task packet must satisfy the Master Build Charter; provider choice never relaxes it."
        "\n\nFROZEN CONTRACT:\n" + json.dumps(shared_contract, indent=2)
        + "\n\n" + make_context(manifest["task"], repo, config) + "\n\n" + joined
    )
    emit_event(manifest["run_id"], "planning", lead, "started", "Synthesizing recovered council plan.")
    final_plan = worker_call(lead, synthesis_prompt, repo, config)
    valid = (
        final_plan_is_substantive(final_plan)
        and final_plan_references_contract(final_plan, SHARED_CONTRACT_VERSION)
        and final_plan_references_charter(final_plan, MASTER_BUILD_CHARTER_VERSION)
    )
    write_file(run_dir / "FINAL_PLAN.md", final_plan)
    manifest.update({
        "status": "planned" if valid else "plan_invalid",
        "shared_contract_file": SHARED_CONTRACT_FILE,
        "shared_contract_version": SHARED_CONTRACT_VERSION,
        "master_build_charter_file": MASTER_BUILD_CHARTER_FILE,
        "master_build_charter_version": MASTER_BUILD_CHARTER_VERSION,
        "shared_contract": shared_contract,
        "final_plan_file": "FINAL_PLAN.md",
        "final_plan": final_plan,
        "final_plan_valid": valid,
        "finalized_at": dt.datetime.now().isoformat(timespec="seconds"),
    })
    write_json(run_dir / "PLAN_MANIFEST.json", manifest)
    emit_event(
        manifest["run_id"], "planning", lead, "completed" if valid else "failed",
        "Recovered final plan is ready for approval." if valid else "Recovered final plan omitted the required contract or charter reference.",
        "message", artifact="FINAL_PLAN.md",
    )
    if not valid:
        raise RuntimeError("Recovered final plan is invalid; inspect FINAL_PLAN.md.")
    emit_event(manifest["run_id"], "planning", "foreman", "completed", "Final plan is ready for approval.")
    return run_dir, manifest

def _json_blobs_from_text(text):
    """Return JSON arrays/objects found in fenced plan text."""
    blobs = []
    if not text:
        return blobs
    for match in re.finditer(r"```(?:json)?\s*([\s\S]*?)```", text):
        raw = match.group(1).strip()
        try:
            blobs.append(json.loads(raw))
        except json.JSONDecodeError:
            continue
    return blobs


def _as_packet_dicts(value):
    if isinstance(value, list):
        return [item for item in value if isinstance(item, dict) and item.get("packet_id")]
    if isinstance(value, dict) and value.get("packet_id"):
        return [value]
    if isinstance(value, dict) and isinstance(value.get("packets"), list):
        return [item for item in value["packets"] if isinstance(item, dict) and item.get("packet_id")]
    return []


def plan_dict_to_task_packet(value, *, plan_id, repo_id, contract_version):
    """Turn a plan/governance packet object into a local Qwen TaskPacket, or None."""
    files = value.get("allowed_files") or value.get("allowed_edit_paths") or []
    if isinstance(files, str):
        files = [files]
    files = [path for path in files if isinstance(path, str) and path.strip()]
    verification = value.get("verification") if isinstance(value.get("verification"), dict) else {}
    commands = (
        verification.get("required_commands")
        or value.get("allowed_commands")
        or value.get("required_successful_commands")
        or []
    )
    if isinstance(commands, str):
        commands = [commands]
    commands = [cmd for cmd in commands if isinstance(cmd, str) and cmd.strip()]
    task = value.get("task") or value.get("goal") or value.get("acceptance_criteria")
    if isinstance(task, list):
        task = "; ".join(str(item) for item in task)
    if not files or not commands or not isinstance(task, str) or not task.strip():
        return None
    reads = value.get("allowed_read_paths") or files
    if isinstance(reads, str):
        reads = [reads]
    return TaskPacket(
        packet_id=str(value["packet_id"]),
        task=task.strip(),
        allowed_read_paths=tuple(str(path) for path in reads if str(path).strip()),
        allowed_edit_paths=tuple(files),
        allowed_commands=tuple(commands),
        required_successful_commands=tuple(commands),
        allowed_create_paths=tuple(value.get("allowed_create_paths", ()) or ()),
        plan_id=str(value.get("plan_id") or plan_id),
        repo_id=str(value.get("repo_id") or repo_id),
        contract_version=str(value.get("contract_version") or contract_version),
        charter_version=str(value.get("charter_version") or MASTER_BUILD_CHARTER_VERSION),
        owner=str(value.get("owner") or "ollama"),
        forbidden_scope=tuple(value.get("forbidden_scope") or ("secrets",)),
        acceptance_criteria=tuple(value.get("acceptance_criteria") or (task.strip(),)),
        escalation_conditions=tuple(value.get("escalation_conditions") or ("verification failed",)),
        workspace=value.get("workspace") if isinstance(value.get("workspace"), dict) else {"mode": "local-repo"},
        git_checkpoint=value.get("git_checkpoint") if isinstance(value.get("git_checkpoint"), dict) else {"required_after_verification": False},
        memory_tags=tuple(value.get("memory_tags") or ()),
    )


def load_governed_task_packets(run_id, repo, config):
    """Load plan-bound packets from run artifacts. Empty means the charter block stays."""
    run_dir = STATE_DIR / run_id
    manifest = {}
    manifest_path = run_dir / "PLAN_MANIFEST.json"
    if manifest_path.exists():
        try:
            manifest = read_json(manifest_path)
        except (OSError, json.JSONDecodeError):
            manifest = {}
    plan_id = str(manifest.get("plan_id") or "")
    repo_id = str(manifest.get("repo_id") or repo_identity(repo))
    contract_version = str(manifest.get("shared_contract_version") or SHARED_CONTRACT_VERSION)
    sources = []
    packets_path = run_dir / "TASK_PACKETS.json"
    if packets_path.exists():
        try:
            sources.append(json.loads(packets_path.read_text(encoding="utf-8")))
        except (OSError, json.JSONDecodeError):
            pass
    if manifest.get("task_packets") is not None:
        sources.append(manifest.get("task_packets"))
    plan_path = run_dir / "FINAL_PLAN.md"
    if plan_path.exists():
        sources.extend(_json_blobs_from_text(plan_path.read_text(encoding="utf-8", errors="replace")))
    packets = []
    seen = set()
    for source in sources:
        for raw in _as_packet_dicts(source):
            packet = plan_dict_to_task_packet(
                raw, plan_id=plan_id, repo_id=repo_id, contract_version=contract_version
            )
            if packet is None or packet.packet_id in seen:
                continue
            seen.add(packet.packet_id)
            packets.append(packet)
    return packets, plan_id or (packets[0].plan_id if packets else ""), contract_version


def local_heavy_execute(task, plan_text, repo, config, run_id):
    packets, plan_id, contract_version = load_governed_task_packets(run_id, repo, config)
    if config.get("policy", {}).get("enforce_master_build_charter", True) and not packets:
        reason = (
            "Master Build Charter requires validated, plan-bound task packets before any worker "
            "receives implementation work. Raw plan-text execution is disabled."
        )
        emit_event(run_id, "build", "foreman", "blocked", reason)
        return f"WORKER=foreman\nBLOCKED: {reason}"
    if not packets:
        prompt = read_file(HERE / "prompts" / "LOCAL_WORKHORSE.md")
        prompt += f"\n\nORIGINAL TASK:\n{task}\n\nAPPROVED PLAN:\n{plan_text}\n\n"
        emit_event(run_id, "build", "ollama", "started", "Starting local work pass.")
        result = worker_call("ollama", prompt, repo, config)
        write_file(STATE_DIR / run_id / "local_execution.md", result)
        emit_event(
            run_id,
            "build",
            "ollama",
            "failed" if needs_escalation(result, []) else "completed",
            output_excerpt(result),
            "message",
            artifact="local_execution.md",
        )
        return result

    emit_event(run_id, "build", "ollama", "started", f"Starting governed local packet queue ({len(packets)}).")
    model = ((config.get("workers") or {}).get("ollama") or {}).get("model", "qwen2.5-coder:3b")
    queue = VerifiedPacketQueue(
        Path(repo).resolve(),
        tuple(packets),
        model=str(model),
        plan_id=plan_id,
        contract_version=contract_version,
        memory_root=STATE_DIR / "memory",
        run_id=run_id,
    )
    result = queue.run()
    rendered = json.dumps(result, indent=2, ensure_ascii=True)
    write_file(STATE_DIR / run_id / "local_execution.md", rendered)
    completed = bool(result.get("completed"))
    emit_event(
        run_id,
        "build",
        "ollama",
        "completed" if completed else "failed",
        "Governed local packets verified." if completed else result.get("reason", "Governed packet queue stopped."),
        "message",
        artifact="local_execution.md",
    )
    if completed:
        return f"WORKER=ollama\nCOMPLETED: {len(result.get('results', []))} governed packet(s) verified.\n"
    return f"WORKER=ollama\nBLOCKED: {result.get('reason', 'Governed packet queue stopped.')}\n"

def verify(repo, config, run_id):
    results = []
    for cmd in config["project"].get("verify_commands", []):
        emit_event(run_id, "verification", "foreman", "started", f"Running: {cmd}", command=cmd)
        argv = shlex.split(cmd)
        try:
            code, out = run_cmd(argv, repo, timeout=config["project"].get("verify_timeout_seconds", 1200))
        except FileNotFoundError:
            code, out = 127, f"command not found: {argv[0]}"
        except subprocess.TimeoutExpired:
            code, out = 124, f"timeout: {cmd}"
        results.append({"command": cmd, "exit": code, "output": out[-12000:]})
        emit_event(
            run_id,
            "verification",
            "foreman",
            "completed" if code == 0 else "failed",
            f"{'Passed' if code == 0 else 'Failed'}: {cmd}",
            command=cmd,
            exit_code=code,
        )
    write_file(STATE_DIR / run_id / "verification.json", json.dumps(results, indent=2))
    return results

def needs_escalation(local_output, verification):
    if local_output.startswith("WORKER=ollama\nERROR"):
        return True
    if any(r["exit"] != 0 for r in verification):
        return True
    markers = ["BLOCKED", "UNRESOLVED", "CANNOT COMPLETE", "NEED ESCALATION"]
    up = local_output.upper()
    return any(m in up for m in markers)

def escalate(task, plan_text, local_output, verification, repo, config, run_id):
    prompt = read_file(HERE / "prompts" / "ESCALATE.md")
    prompt += f"""
ORIGINAL TASK:
{task}

APPROVED PLAN:
{plan_text}

LOCAL WORKER REPORT:
{local_output}

VERIFICATION:
{json.dumps(verification, indent=2)}
"""
    # Grok is the fast cloud builder; Codex then integrates any remaining cross-cutting repair.
    emit_event(run_id, "repair", "grok", "started", "Starting Grok Build repair pass.")
    grok_out = worker_call("grok", prompt, repo, config)
    write_file(STATE_DIR / run_id / "escalation_grok.md", grok_out)
    emit_event(run_id, "repair", "grok", "completed", output_excerpt(grok_out), "message", artifact="escalation_grok.md")
    verification2 = verify(repo, config, run_id + "_after_grok")
    uses_codex = (config.get("policy") or {}).get("integration_owner", "codex") == "codex"
    if any(r["exit"] != 0 for r in verification2) and uses_codex:
        codex_prompt = prompt + "\n\nGROK BUILD RESULT:\n" + grok_out + "\n\nIntegrate and fix remaining failures only."
        emit_event(run_id, "repair", "codex", "started", "Starting Codex integration repair pass.")
        codex_out = worker_call("codex", codex_prompt, repo, config)
        write_file(STATE_DIR / run_id / "escalation_codex.md", codex_out)
        emit_event(run_id, "repair", "codex", "completed", output_excerpt(codex_out), "message", artifact="escalation_codex.md")
    elif any(r["exit"] != 0 for r in verification2):
        emit_event(run_id, "repair", "foreman", "blocked", "Codex integration skipped; integration owner is not Codex.")
    return verify(repo, config, run_id + "_after_escalation")

def grok_grade(task, plan_text, verification, repo, config, run_id):
    prompt = read_file(HERE / "prompts" / "GROK_GRADER.md")
    prompt += f"""
ORIGINAL REQUEST:
{task}

APPROVED PLAN:
{plan_text}

VERIFICATION RESULTS:
{json.dumps(verification, indent=2)}

PROJECT ROOT:
{repo}
"""
    emit_event(run_id, "grading", "grok", "started", "Starting independent final grade.")
    result = worker_call("grok", prompt, repo, config)
    write_file(STATE_DIR / run_id / "GROK_GRADE.md", result)
    score_match = re.search(r"OVERALL SCORE:\s*(\d{1,3})/100", result, re.IGNORECASE)
    verdict_match = re.search(r"VERDICT:\s*(SHIP|REPAIR|FAIL)", result, re.IGNORECASE)
    emit_event(
        run_id,
        "grading",
        "grok",
        "completed",
        output_excerpt(result),
        "grade",
        score=int(score_match.group(1)) if score_match else None,
        verdict=verdict_match.group(1).upper() if verdict_match else None,
        artifact="GROK_GRADE.md",
    )
    return result

def run_pipeline(task, repo, config, requested_lead="auto", from_plan=False, plan_id=None, run_id=None):
    run_id = resolve_run_id(run_id)
    print(f"\n=== AI BUILDER FOREMAN :: {run_id} ===")
    if from_plan:
        plan_dir, manifest, final_plan = find_latest_plan(repo, plan_id)
        approved = approve_plan(manifest["run_id"])
        task = approved["task"]
        plan_text = final_plan
        emit_event(run_id, "approval", "foreman", "completed", f"Approved saved plan {approved['plan_id']}.")
        print(
            f"1/6 Using approved plan {approved['plan_id']} led by {approved['selected_lead']}: "
            f"{plan_dir / 'FINAL_PLAN.md'}"
        )
    else:
        print("1/6 Planning council...")
        plan_text, _, selected_lead = plan(task, repo, config, run_id, requested_lead)
        if selected_lead is None:
            raise RuntimeError(plan_text)
        print(f"Plan saved (lead: {selected_lead}): {STATE_DIR / run_id / 'FINAL_PLAN.md'}")

    print("2/6 Local Qwen heavy-work pass...")
    local_out = local_heavy_execute(task, plan_text, repo, config, run_id)

    if "MASTER BUILD CHARTER REQUIRES VALIDATED" in local_out.upper():
        print("Build blocked: create validated task packets before dispatching any worker.")
        return

    print("3/6 Local verification...")
    verification = verify(repo, config, run_id)

    if needs_escalation(local_out, verification):
        print("4/6 Escalating blocked/hard work to Codex/Claude...")
        verification = escalate(task, plan_text, local_out, verification, repo, config, run_id)
    else:
        print("4/6 No cloud escalation needed.")

    print("5/6 Grok final grading...")
    grade = grok_grade(task, plan_text, verification, repo, config, run_id)

    print("6/6 Done. Final grade saved.")
    print("\n=== GROK GRADE ===\n")
    print(grade)
    print(f"\nRun artifacts: {STATE_DIR / run_id}")

def main():
    # The planner can legitimately emit non-ASCII text; Windows' legacy console encoding must not
    # turn a successful worker run into a UnicodeEncodeError.
    for stream in (sys.stdout, sys.stderr):
        if hasattr(stream, "reconfigure"):
            stream.reconfigure(encoding="utf-8", errors="replace")
    ap = argparse.ArgumentParser()
    ap.add_argument("command", choices=["plan","finalize-plan","build","fix","debug","review"])
    ap.add_argument("task", nargs="*", help="short task description")
    ap.add_argument("--repo", default=".", help="project directory")
    ap.add_argument("--lead", choices=LEADS, default="auto", help="planning lead (default: auto)")
    ap.add_argument("--from-plan", action="store_true", help="build from the latest saved plan for --repo")
    ap.add_argument("--plan-id", help="exact saved plan ID to use with --from-plan")
    ap.add_argument(
        "--run-id",
        default=None,
        help="durable run identity (panel-contract-v1.2); plan/build/review only",
    )
    args = ap.parse_args()
    config = load_config()
    repo = Path(args.repo).resolve()
    task = " ".join(args.task).strip()
    if args.from_plan and args.command != "build":
        ap.error("--from-plan is only valid with the build command.")
    if args.from_plan and task:
        ap.error("Do not provide a new task with --from-plan; it executes the saved plan.")
    if args.plan_id and not args.from_plan and args.command != "finalize-plan":
        ap.error("--plan-id is only valid with --from-plan or finalize-plan.")
    if args.run_id is not None:
        if args.command not in RUN_ID_COMMANDS:
            ap.error("--run-id is only valid with plan, build, or review.")
        if not is_valid_run_id(args.run_id):
            ap.error("--run-id must match ^[A-Za-z0-9_-]{1,80}$")
    if not task:
        task = f"{args.command.upper()} the current project according to project rules."

    if args.command == "finalize-plan":
        if not args.plan_id:
            ap.error("finalize-plan requires --plan-id.")
        run_dir, manifest = finalize_contract_invalid_plan(repo, config, args.plan_id)
        print(f"Recovered plan is ready: {run_dir / 'FINAL_PLAN.md'}")
    elif args.command == "plan":
        try:
            rid = resolve_run_id(args.run_id)
        except (ValueError, FileExistsError) as exc:
            print(str(exc), file=sys.stderr)
            return 2
        plan_text, _, selected_lead = plan(task, repo, config, rid, args.lead)
        if selected_lead is None:
            print(plan_text, file=sys.stderr)
            return 2
        print(f"\n=== FINAL PLAN (lead: {selected_lead}) ===\n")
        print(plan_text)
    elif args.command == "review":
        try:
            rid = resolve_run_id(args.run_id)
        except (ValueError, FileExistsError) as exc:
            print(str(exc), file=sys.stderr)
            return 2
        verification = verify(repo, config, rid)
        print(grok_grade(task, "Review current repository state.", verification, repo, config, rid))
    else:
        try:
            run_pipeline(
                f"{args.command.upper()}: {task}" if not args.from_plan else task,
                repo,
                config,
                args.lead,
                args.from_plan,
                args.plan_id,
                args.run_id if args.command == "build" else None,
            )
        except (ValueError, FileExistsError) as exc:
            print(str(exc), file=sys.stderr)
            return 2

if __name__ == "__main__":
    sys.exit(main() or 0)
