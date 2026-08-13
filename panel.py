#!/usr/bin/env python3
"""Local HTTP API for the AI Builder control panel.

This module deliberately does not import ``builder``. It reads only durable
foreman artifacts and invokes the tested CLI through bounded argv lists.
"""

from __future__ import annotations

import argparse
import datetime as dt
import hashlib
import json
import os
import re
import signal
import mimetypes
import subprocess
import sys
import threading
import time
import urllib.parse
import urllib.request
import uuid
from http import HTTPStatus
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from typing import Any

from builder_memory import BuilderMemory, MemoryValidationError

HERE = Path(__file__).resolve().parent
STATE_DIR = HERE / ".builder_state"
BUILDER_PATH = HERE / "builder.py"
PLAN_ID_PATTERN = re.compile(r"^[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}$")
LEADS = {"auto", "codex", "claude", "grok", "ollama", "qwen"}
ARTIFACT_ALLOWLIST = frozenset({
    "FINAL_PLAN.md", "COUNCIL_FAILURE.md", "GROK_GRADE.md", "plan_codex.md",
    "plan_claude.md", "plan_grok.md", "plan_ollama.md", "events.jsonl",
    "verification.json", "local_execution.md", "escalation_grok.md",
    "escalation_codex.md", "escalation_claude.md",
})
MESSAGE_RECIPIENTS = frozenset({"foreman", "ollama", "codex", "grok", "claude"})
MEMORY_WORKERS = frozenset({"ollama", "grok", "codex", "claude"})
MAX_ARTIFACT_BYTES = 512 * 1024
PROJECT_HISTORY_LIMIT = 20
PROJECT_HISTORY_NAME = "project_history.json"
# v2 command-center is a static Next.js export. The prior Vite output remains
# intact under ui/dist as a rollback artifact until the redesign is accepted.
UI_DIST = HERE / "ui_next_dist"
CHAT_UI = HERE / "ui_chat.html"
CHAT_DIR = STATE_DIR / "foreman_chat"
CHAT_EVENTS = CHAT_DIR / "events.jsonl"
_job_lock = threading.Lock()
_active_job: dict[str, Any] | None = None
_chat_threads: set[str] = set()
_chat_threads_lock = threading.Lock()


def repo_identity(repo: Path) -> str:
    return hashlib.sha256(str(repo.resolve()).encode("utf-8")).hexdigest()


def read_chat_events(after: int = 0) -> tuple[list[dict[str, Any]], int]:
    if not CHAT_EVENTS.exists():
        return [], 0
    lines = CHAT_EVENTS.read_text(encoding="utf-8", errors="replace").splitlines()
    events: list[dict[str, Any]] = []
    for line in lines[after:]:
        try:
            value = json.loads(line)
        except json.JSONDecodeError:
            continue
        if isinstance(value, dict):
            events.append(value)
    return events, len(lines)


def append_chat_event(worker: str, status: str, message: str, **extra: Any) -> None:
    CHAT_DIR.mkdir(parents=True, exist_ok=True)
    event = {
        "time": dt.datetime.now().isoformat(timespec="seconds"),
        "job_id": "foreman-chat",
        "type": "message",
        "phase": "chat",
        "worker": worker,
        "status": status,
        "message": message,
    }
    event.update({key: value for key, value in extra.items() if value is not None})
    with CHAT_EVENTS.open("a", encoding="utf-8", newline="\n") as handle:
        handle.write(json.dumps(event, ensure_ascii=False) + "\n")


def foreman_chat_turn(text: str, message_id: str) -> None:
    try:
        append_chat_event("codex", "working", "Codex is reviewing your request and the current builder state.", message_id=message_id)
        cfg = safe_json(HERE / "config.json") or {}
        spec = ((cfg.get("workers") or {}).get("codex") or {})
        command = spec.get("command")
        if not isinstance(command, list) or not command:
            raise RuntimeError("Codex foreman command is not configured")
        prompt = (
            "You are the AI Builder foreman. The user is speaking directly to you in a normal chat. "
            "Answer clearly, explain what is happening, and decide delegation internally. "
            "Do not ask the user to activate a run, select a run, open a drawer, or use terminal commands. "
            "If work needs to start, describe the next safe delegated action and preserve the existing build rules. "
            "Never claim a worker completed work without evidence. Keep the response under 600 words.\n\n"
            f"User message:\n{text}\n\n"
            "Recent builder runs:\n" + json.dumps(list_runs()[:8], ensure_ascii=False)
        )
        rendered = [str(part) for part in command if part != "{output_file}"]
        rendered = [part for part in rendered if part not in {"--output-last-message"}]
        result = subprocess.run(
            rendered,
            cwd=str(HERE),
            input=prompt,
            capture_output=True,
            text=True,
            timeout=int(spec.get("timeout_seconds", 300)),
            shell=False,
        )
        answer = (result.stdout or result.stderr or "").strip()
        if result.returncode != 0:
            raise RuntimeError(f"Codex exited {result.returncode}: {answer[-1200:]}")
        if not answer:
            raise RuntimeError("Codex returned an empty response")
        append_chat_event("codex", "completed", answer, message_id=message_id)
    except Exception as exc:
        append_chat_event("codex", "failed", f"Codex could not answer this turn: {type(exc).__name__}: {exc}", message_id=message_id)
    finally:
        with _chat_threads_lock:
            _chat_threads.discard("foreman-chat")


def project_history_path() -> Path:
    """Bounded history store under the durable panel state directory."""
    return STATE_DIR / PROJECT_HISTORY_NAME


def _history_entry_path(raw: str) -> Path | None:
    """Resolve a stored path string, or return None when it cannot be used."""
    try:
        path = Path(raw).expanduser().resolve()
    except (OSError, RuntimeError, ValueError):
        return None
    return path


def load_project_history() -> list[dict[str, str]]:
    """Load persisted project history entries without validating directories."""
    data = safe_json(project_history_path())
    if not data:
        return []
    raw_projects = data.get("projects")
    if not isinstance(raw_projects, list):
        return []
    entries: list[dict[str, str]] = []
    for item in raw_projects:
        if not isinstance(item, dict):
            continue
        path = item.get("path")
        last_used_at = item.get("last_used_at")
        if isinstance(path, str) and path.strip() and isinstance(last_used_at, str) and last_used_at.strip():
            entries.append({"path": path, "last_used_at": last_used_at})
    return entries


def save_project_history(entries: list[dict[str, str]]) -> None:
    """Persist only accepted local repository paths and timestamps."""
    STATE_DIR.mkdir(exist_ok=True)
    payload = {"projects": entries[:PROJECT_HISTORY_LIMIT]}
    project_history_path().write_text(
        json.dumps(payload, ensure_ascii=False, indent=2) + "\n",
        encoding="utf-8",
    )


def record_project(repo: Path) -> None:
    """Record a successfully accepted plan repository as most-recent history."""
    resolved = str(repo.resolve())
    timestamp = dt.datetime.now().isoformat(timespec="seconds")
    entries = load_project_history()
    deduped: list[dict[str, str]] = []
    for entry in entries:
        existing = _history_entry_path(entry["path"])
        if existing is not None and str(existing) == resolved:
            continue
        if entry["path"] == resolved:
            continue
        deduped.append(entry)
    deduped.insert(0, {"path": resolved, "last_used_at": timestamp})
    save_project_history(deduped[:PROJECT_HISTORY_LIMIT])


def list_projects() -> list[dict[str, str]]:
    """Return newest-first history for existing directories only (max 20)."""
    seen: set[str] = set()
    projects: list[dict[str, str]] = []
    for entry in load_project_history():
        path = _history_entry_path(entry["path"])
        if path is None or not path.is_dir():
            continue
        key = str(path)
        if key in seen:
            continue
        seen.add(key)
        projects.append({
            "path": key,
            "label": path.name,
            "last_used_at": entry["last_used_at"],
        })
        if len(projects) >= PROJECT_HISTORY_LIMIT:
            break
    return projects


def json_error(handler: BaseHTTPRequestHandler, status: int, message: str) -> None:
    handler.send_json(status, {"error": message})


def safe_json(path: Path) -> dict[str, Any] | None:
    try:
        value = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError):
        return None
    return value if isinstance(value, dict) else None


def run_dir(run_id: str) -> Path | None:
    if not re.fullmatch(r"[A-Za-z0-9_-]{1,80}", run_id):
        return None
    candidate = (STATE_DIR / run_id).resolve()
    try:
        candidate.relative_to(STATE_DIR.resolve())
    except ValueError:
        return None
    return candidate if candidate.is_dir() else None


def manifest_summary(path: Path) -> dict[str, Any]:
    manifest = safe_json(path / "PLAN_MANIFEST.json")
    if not manifest:
        return {
            "run_id": path.name, "status": "incomplete", "created_at": None,
            "task": "Run artifacts without a plan manifest", "selected_lead": None,
            "final_plan_valid": False, "has_grade": (path / "GROK_GRADE.md").exists(),
            "has_events": (path / "events.jsonl").exists(), "incomplete": True,
        }
    return {
        "run_id": path.name,
        "status": manifest.get("status", "incomplete"),
        "created_at": manifest.get("created_at"),
        "task": manifest.get("task", ""),
        "selected_lead": manifest.get("selected_lead"),
        "final_plan_valid": bool(manifest.get("final_plan_valid")),
        "has_grade": (path / "GROK_GRADE.md").exists(),
        "has_events": (path / "events.jsonl").exists(),
        "incomplete": False,
    }


def list_runs() -> list[dict[str, Any]]:
    STATE_DIR.mkdir(exist_ok=True)
    # The state directory also contains internal ledgers (for example memory,
    # watchdog, and handoff folders).  A conversation is a governed run only
    # after its manifest has been created; exposing anything else creates a
    # blank, misleading thread in the command center.
    runs = [
        manifest_summary(path)
        for path in STATE_DIR.iterdir()
        if path.is_dir() and (path / "PLAN_MANIFEST.json").exists()
    ]
    return sorted(runs, key=lambda item: item.get("created_at") or item["run_id"], reverse=True)


def read_events(path: Path, after: int) -> tuple[list[dict[str, Any]], int]:
    events_path = path / "events.jsonl"
    if not events_path.exists():
        return [], 0
    events: list[dict[str, Any]] = []
    try:
        lines = events_path.read_text(encoding="utf-8", errors="replace").splitlines()
    except OSError:
        return [], 0
    for line in lines[max(after, 0):]:
        try:
            value = json.loads(line)
        except json.JSONDecodeError:
            continue
        if isinstance(value, dict):
            events.append(value)
    return events, len(lines)


def panel_python() -> str:
    venv = HERE / ".venv" / "Scripts" / "python.exe"
    return str(venv if venv.exists() else Path(sys.executable))


def public_settings() -> dict[str, Any]:
    config = safe_json(HERE / "config.json") or {}
    policy = config.get("policy", {}) if isinstance(config.get("policy"), dict) else {}
    workers = config.get("workers", {}) if isinstance(config.get("workers"), dict) else {}
    availability: dict[str, str] = {}
    for name, spec in workers.items():
        if not isinstance(spec, dict) or not spec.get("enabled", True):
            availability[name] = "disabled"
        elif name == "ollama":
            try:
                with urllib.request.urlopen(str(spec.get("base_url", "http://127.0.0.1:11434")).rstrip("/") + "/api/tags", timeout=1):
                    availability[name] = "available"
            except OSError:
                availability[name] = "unreachable"
        else:
            command = spec.get("command", [""])
            executable = Path(command[0]) if isinstance(command, list) and command else Path("")
            availability[name] = "configured" if executable.is_file() else "unavailable"
    return {"cloud_lock": bool(policy.get("cloud_lock", True)), "cloud_spend_mode": policy.get("cloud_spend_mode", "conserve"), "providers": availability}


def memory_profile(worker: str) -> dict[str, Any]:
    """Return only evidence-derived local outcome counts for one known worker."""
    if worker not in MEMORY_WORKERS:
        raise ValueError("memory worker is invalid")
    try:
        return BuilderMemory(STATE_DIR / "memory").worker_profile(worker)
    except MemoryValidationError as exc:
        raise RuntimeError("memory profile is unavailable") from exc


def set_cloud_lock(value: bool) -> dict[str, Any]:
    path = HERE / "config.json"
    config = safe_json(path)
    if not config:
        raise RuntimeError("settings are unavailable")
    policy = config.setdefault("policy", {})
    if not isinstance(policy, dict):
        raise RuntimeError("settings are invalid")
    policy["cloud_lock"] = value
    path.write_text(json.dumps(config, indent=2) + "\n", encoding="utf-8")
    return public_settings()


def validate_repo(raw: Any) -> Path:
    if not isinstance(raw, str) or not raw.strip():
        raise ValueError("repo must be an existing directory")
    path = Path(raw).expanduser().resolve()
    if not path.is_dir():
        raise ValueError("repo must be an existing directory")
    return path


def plan_for(repo: Path, plan_id: str) -> tuple[Path, dict[str, Any]]:
    if not PLAN_ID_PATTERN.fullmatch(plan_id):
        raise ValueError("plan_id must be UUID-shaped")
    expected = repo_identity(repo)
    candidates: list[tuple[Path, dict[str, Any]]] = []
    for path in STATE_DIR.glob("*/PLAN_MANIFEST.json"):
        manifest = safe_json(path)
        if not manifest:
            continue
        if manifest.get("plan_id") == plan_id and manifest.get("repo_id") == expected:
            candidates.append((path, manifest))
    if not candidates:
        raise FileNotFoundError("no matching plan")
    path, manifest = max(candidates, key=lambda candidate: candidate[0].parent.name)
    if manifest.get("status") not in {"planned", "approved"}:
        raise RuntimeError(f"plan not in buildable state: {manifest.get('status')}")
    try:
        created = dt.datetime.fromisoformat(str(manifest["created_at"]))
    except (KeyError, TypeError, ValueError):
        raise RuntimeError("plan has invalid creation time") from None
    if dt.datetime.now(created.tzinfo) - created > dt.timedelta(days=7):
        raise TimeoutError("plan expired")
    return path.parent, manifest


def run_plan(directory: Path) -> dict[str, Any]:
    """Return the explicit read-only plan for one run directory only.

    Looks solely at that run's ``PLAN_MANIFEST.json`` — never scans other
    repositories or run folders. Raises ``RuntimeError`` for incomplete,
    invalid, expired, non-buildable, or malformed plan state.
    """
    manifest = safe_json(directory / "PLAN_MANIFEST.json")
    if not manifest:
        raise RuntimeError("plan is incomplete or malformed")

    if not manifest.get("final_plan_valid"):
        raise RuntimeError("plan is not valid")

    final_plan = manifest.get("final_plan")
    if not isinstance(final_plan, str) or not final_plan.strip():
        raise RuntimeError("plan is incomplete or malformed")

    plan_id = manifest.get("plan_id")
    if not isinstance(plan_id, str) or not PLAN_ID_PATTERN.fullmatch(plan_id):
        raise RuntimeError("plan is incomplete or malformed")

    try:
        repo = validate_repo(manifest.get("repo"))
    except ValueError as exc:
        raise RuntimeError("plan is incomplete or malformed") from exc

    status = manifest.get("status")
    if status not in {"planned", "approved"}:
        raise RuntimeError(f"plan not in buildable state: {status}")

    try:
        created = dt.datetime.fromisoformat(str(manifest["created_at"]))
    except (KeyError, TypeError, ValueError):
        raise RuntimeError("plan has invalid creation time") from None
    if dt.datetime.now(created.tzinfo) - created > dt.timedelta(days=7):
        raise RuntimeError("plan expired")

    task = manifest.get("task", "")
    selected_lead = manifest.get("selected_lead", "")
    return {
        "run_id": directory.name,
        "plan_id": plan_id,
        "repo": str(repo),
        "task": task if isinstance(task, str) else str(task),
        "selected_lead": selected_lead if isinstance(selected_lead, str) else str(selected_lead or ""),
        "status": status,
        "created_at": manifest["created_at"] if isinstance(manifest.get("created_at"), str) else str(manifest["created_at"]),
        "final_plan_valid": True,
        "buildable": True,
        "final_plan": final_plan,
    }


def start_job(command: list[str], kind: str, repo: Path, plan_id: str | None = None) -> dict[str, Any]:
    global _active_job
    with _job_lock:
        if _active_job and _active_job["process"].poll() is None:
            raise RuntimeError(_active_job["job_id"])
        STATE_DIR.mkdir(exist_ok=True)
        # Generate once: panel job_id is the durable builder run id (panel-contract-v1.2).
        job_id = f"panel-{dt.datetime.now().strftime('%Y%m%d_%H%M%S')}-{kind}"
        log_dir = STATE_DIR / job_id
        log_dir.mkdir(exist_ok=False)
        log_path = log_dir / "panel_job.log"
        log_handle = log_path.open("w", encoding="utf-8", newline="\n")
        # Bound argv only — no shell — and thread the same ID as --run-id.
        argv = list(command) + ["--run-id", job_id]
        flags = subprocess.CREATE_NEW_PROCESS_GROUP if os.name == "nt" else 0
        process = subprocess.Popen(
            argv, cwd=HERE, stdout=log_handle, stderr=subprocess.STDOUT,
            text=True, shell=False, creationflags=flags,
        )
        _active_job = {
            "job_id": job_id, "kind": kind, "repo": str(repo), "plan_id": plan_id,
            "process": process, "log_path": str(log_path), "started_at": dt.datetime.now().isoformat(timespec="seconds"),
            "log_handle": log_handle,
        }
        return {"job_id": job_id, "status": "started", "plan_id": plan_id}


def current_job() -> dict[str, Any] | None:
    global _active_job
    with _job_lock:
        if not _active_job:
            return None
        process = _active_job["process"]
        code = process.poll()
        response = {key: value for key, value in _active_job.items() if key not in {"process", "log_handle"}}
        response["status"] = "running" if code is None else ("completed" if code == 0 else "failed")
        response["exit_code"] = code
        if code is not None:
            _active_job["log_handle"].close()
            _active_job = None
        return response


class PanelConflict(RuntimeError):
    """A request is valid but cannot be applied to the current durable job."""


def queue_message(run_id: str, raw_text: Any, raw_recipient: Any = "foreman") -> dict[str, str]:
    """Persist a user message and start one real local response turn."""
    active = current_job()
    if not active or active.get("status") != "running" or active.get("job_id") != run_id:
        raise PanelConflict("run is not active; message was not queued")
    directory = run_dir(run_id)
    if not directory:
        raise PanelConflict("run is not active; message was not queued")
    if not isinstance(raw_text, str) or not 1 <= len(raw_text.strip()) <= 1000:
        raise ValueError("text must contain 1 to 1000 characters")
    recipient = raw_recipient if raw_recipient is not None else "foreman"
    if not isinstance(recipient, str) or recipient not in MESSAGE_RECIPIENTS:
        raise ValueError("recipient is invalid")
    message_id = str(uuid.uuid4())
    event = {
        "time": dt.datetime.now().isoformat(timespec="seconds"),
        "job_id": run_id,
        "type": "message",
        "phase": "control",
        "worker": "user",
        "status": "queued",
        "message": raw_text.strip(),
        "recipient": recipient,
        "message_id": message_id,
    }
    for filename in ("events.jsonl", "control_inbox.jsonl"):
        with (directory / filename).open("a", encoding="utf-8", newline="\n") as handle:
            handle.write(json.dumps(event, ensure_ascii=False) + "\n")
    with _chat_threads_lock:
        # Contract tests use a fake process to exercise durable queue writes;
        # only a real launched job may start the asynchronous local reply.
        active_process = active.get("process") if active else None
        can_start_response = isinstance(active_process, subprocess.Popen)
        if run_id not in _chat_threads and can_start_response:
            _chat_threads.add(run_id)
            threading.Thread(
                target=_chat_response_turn,
                args=(run_id, directory, raw_text.strip(), recipient),
                daemon=True,
                name=f"ai-builder-chat-{run_id[:8]}",
            ).start()
            response_status = "responding"
        else:
            response_status = "queued"
    # Preserve the existing queue contract; the durable event stream reports
    # the actual responding/completed/failed state asynchronously.
    return {"message_id": message_id, "status": "queued", "response_status": response_status}


def _chat_event(directory: Path, run_id: str, worker: str, status: str, message: str, **extra: Any) -> None:
    """Append one durable chat event; the browser consumes the same JSONL stream."""
    event = {
        "time": dt.datetime.now().isoformat(timespec="seconds"),
        "job_id": run_id,
        "type": "message",
        "phase": "chat",
        "worker": worker,
        "status": status,
        "message": message,
    }
    event.update({key: value for key, value in extra.items() if value is not None})
    with (directory / "events.jsonl").open("a", encoding="utf-8", newline="\n") as handle:
        handle.write(json.dumps(event, ensure_ascii=False) + "\n")


def _chat_response_turn(run_id: str, directory: Path, text: str, recipient: str) -> None:
    """Ask the local Qwen endpoint for a conversational answer to one user turn.

    This is intentionally separate from the coding adapter: chat needs prose,
    while coding packets require strict JSON actions. The answer is still local,
    bounded, persisted, and visible as a real event—not a frontend placeholder.
    """
    try:
        _chat_event(directory, run_id, "ollama", "working", "Reviewing the current run and your question.", recipient=recipient)
        recent: list[dict[str, Any]] = []
        events_path = directory / "events.jsonl"
        if events_path.exists():
            for line in events_path.read_text(encoding="utf-8", errors="replace").splitlines()[-16:]:
                try:
                    value = json.loads(line)
                except json.JSONDecodeError:
                    continue
                if isinstance(value, dict):
                    recent.append({key: value.get(key) for key in ("time", "phase", "worker", "status", "message")})
        manifest = safe_json(directory / "PLAN_MANIFEST.json") or {}
        prompt = (
            "You are the conversational AI Builder crew assistant. Answer the user's question plainly and specifically. "
            "Explain what is actually happening in the current run; never invent progress, tool results, or completed work. "
            "If the job is blocked, say why and what the next safe action is. Keep the answer under 500 words.\n\n"
            f"Requested recipient: {recipient}\n"
            f"Run ID: {run_id}\n"
            f"Plan ID: {manifest.get('plan_id', 'unknown')}\n"
            f"Selected lead: {manifest.get('selected_lead', 'unknown')}\n"
            "Recent durable events:\n" + json.dumps(recent, ensure_ascii=False) + "\n\n"
            f"User: {text}"
        )
        body = json.dumps({
            "model": "qwen2.5-coder:3b",
            "stream": False,
            "messages": [
                {"role": "system", "content": "You are AI Builder's local conversational assistant. Use only the supplied run evidence."},
                {"role": "user", "content": prompt},
            ],
            "options": {"temperature": 0.2, "num_predict": 700, "num_ctx": 8192},
        }).encode("utf-8")
        request = urllib.request.Request(
            "http://127.0.0.1:11434/api/chat",
            data=body,
            headers={"Content-Type": "application/json"},
            method="POST",
        )
        with urllib.request.urlopen(request, timeout=90) as response:
            payload = json.loads(response.read().decode("utf-8"))
        answer = payload.get("message", {}).get("content")
        if not isinstance(answer, str) or not answer.strip():
            raise RuntimeError("local Qwen returned no conversational text")
        _chat_event(directory, run_id, "ollama", "completed", answer.strip(), recipient=recipient)
    except Exception as exc:
        _chat_event(directory, run_id, "ollama", "failed", f"I couldn't answer locally: {type(exc).__name__}: {exc}", recipient=recipient)
    finally:
        with _chat_threads_lock:
            _chat_threads.discard(run_id)


def job_capabilities() -> dict[str, Any]:
    """Backend-derived control availability for the active job.

    Never reports an unsupported control as available. Pause/resume, replan,
    grade_now, and ask_worker remain false until their backends exist.
    """
    active = current_job()
    running = bool(active and active.get("status") == "running")
    actions = {
        "pause": False,
        "resume": False,
        "stop": running,
        "replan": False,
        "grade_now": False,
        "ask_worker": running,
    }
    reasons = {
        "pause": "active CLI does not support cooperative pause",
        "resume": "active CLI does not support cooperative pause",
        "replan": "replan dispatch is not implemented yet",
        "grade_now": "no governed grade packet is active",
    }
    if not running:
        reasons["stop"] = "no active job to stop"
        reasons["ask_worker"] = "no active job to queue a message"
    return {
        "job_id": active["job_id"] if running else None,
        "actions": actions,
        "reasons": reasons,
    }


class PanelHandler(BaseHTTPRequestHandler):
    server_version = "AIBuilderPanel/1.0"

    def log_message(self, _format: str, *_args: object) -> None:
        return

    def send_json(self, status: int, value: Any) -> None:
        body = json.dumps(value, ensure_ascii=False).encode("utf-8")
        self.send_response(status)
        self.send_header("Content-Type", "application/json; charset=utf-8")
        self.send_header("Content-Length", str(len(body)))
        self.send_header("Access-Control-Allow-Origin", "http://127.0.0.1:5173")
        self.end_headers()
        self.wfile.write(body)

    def do_OPTIONS(self) -> None:
        self.send_response(HTTPStatus.NO_CONTENT)
        self.send_header("Access-Control-Allow-Origin", "http://127.0.0.1:5173")
        self.send_header("Access-Control-Allow-Methods", "GET, POST, DELETE, OPTIONS")
        self.send_header("Access-Control-Allow-Headers", "Content-Type")
        self.end_headers()

    def read_body(self) -> dict[str, Any]:
        try:
            size = int(self.headers.get("Content-Length", "0"))
        except ValueError:
            raise ValueError("invalid request body") from None
        if size <= 0 or size > 64 * 1024:
            raise ValueError("request body must be between 1 and 65536 bytes")
        try:
            value = json.loads(self.rfile.read(size).decode("utf-8"))
        except (UnicodeDecodeError, json.JSONDecodeError):
            raise ValueError("request body must be valid JSON") from None
        if not isinstance(value, dict):
            raise ValueError("request body must be a JSON object")
        return value

    def do_GET(self) -> None:
        parsed = urllib.parse.urlparse(self.path)
        parts = [part for part in parsed.path.split("/") if part]
        query = urllib.parse.parse_qs(parsed.query)
        if parsed.path in {"/chat", "/chat/"}:
            if not CHAT_UI.is_file():
                return json_error(self, 404, "route not found")
            data = CHAT_UI.read_bytes()
            self.send_response(200)
            self.send_header("Content-Type", "text/html; charset=utf-8")
            self.send_header("Content-Length", str(len(data)))
            self.end_headers()
            self.wfile.write(data)
            return
        if parsed.path == "/health":
            self.send_json(200, {"status": "ok", "state_dir": str(STATE_DIR), "run_count": len(list_runs())})
            return
        if parsed.path == "/api/runs":
            self.send_json(200, list_runs())
            return
        if parsed.path == "/api/projects":
            self.send_json(200, {"projects": list_projects()})
            return
        if parsed.path == "/api/settings":
            self.send_json(200, public_settings())
            return
        if parsed.path == "/api/chat":
            try:
                after = max(int(query.get("after", ["0"])[0]), 0)
            except ValueError:
                return json_error(self, 400, "after must be a non-negative integer")
            events, total = read_chat_events(after)
            self.send_json(200, {"events": events, "total": total})
            return
        if len(parts) == 4 and parts[:3] == ["api", "memory", "profiles"]:
            try:
                self.send_json(200, memory_profile(parts[3]))
            except ValueError as exc:
                json_error(self, 400, str(exc))
            except RuntimeError as exc:
                json_error(self, 500, str(exc))
            return
        if parsed.path == "/api/jobs/current":
            self.send_json(200, {"job": current_job()})
            return
        if parsed.path == "/api/jobs/current/capabilities":
            self.send_json(200, job_capabilities())
            return
        if parsed.path == "/api/jobs/current/log":
            active = current_job()
            if not active:
                return json_error(self, 404, "no job running")
            try:
                log = Path(str(active["log_path"])).read_text(encoding="utf-8", errors="replace")[-MAX_ARTIFACT_BYTES:]
            except OSError:
                log = ""
            self.send_json(200, {"log": log})
            return
        if len(parts) >= 3 and parts[:2] == ["api", "runs"]:
            directory = run_dir(parts[2])
            if not directory:
                return json_error(self, 404, "run not found")
            if len(parts) == 3:
                manifest = safe_json(directory / "PLAN_MANIFEST.json")
                if not manifest:
                    return self.send_json(200, manifest_summary(directory))
                detail = dict(manifest)
                detail.pop("council_outputs", None)
                detail.pop("final_plan", None)
                detail["incomplete"] = False
                return self.send_json(200, detail)
            if len(parts) == 4 and parts[3] == "plan":
                try:
                    return self.send_json(200, run_plan(directory))
                except RuntimeError as exc:
                    return json_error(self, 409, str(exc))
            if len(parts) == 4 and parts[3] == "events":
                try:
                    after = max(int(query.get("after", ["0"])[0]), 0)
                except ValueError:
                    return json_error(self, 400, "after must be a non-negative integer")
                events, total = read_events(directory, after)
                return self.send_json(200, {"events": events, "total": total})
            if len(parts) == 5 and parts[3] == "artifacts":
                name = urllib.parse.unquote(parts[4])
                if name not in ARTIFACT_ALLOWLIST or any(char in name for char in "/\\:"):
                    return json_error(self, 404, "artifact not available")
                target = (directory / name).resolve()
                try:
                    target.relative_to(directory.resolve())
                except ValueError:
                    return json_error(self, 404, "artifact not available")
                if not target.is_file():
                    return json_error(self, 404, "artifact not found")
                if target.stat().st_size > MAX_ARTIFACT_BYTES:
                    return json_error(self, 413, "artifact exceeds 512 KB limit")
                data = target.read_text(encoding="utf-8", errors="replace").encode("utf-8")
                self.send_response(200)
                self.send_header("Content-Type", "text/plain; charset=utf-8")
                self.send_header("Content-Length", str(len(data)))
                self.send_header("Access-Control-Allow-Origin", "http://127.0.0.1:5173")
                self.end_headers()
                self.wfile.write(data)
                return
        if not parsed.path.startswith("/api/"):
            requested = "index.html" if parsed.path in {"", "/"} else parsed.path.lstrip("/")
            target = (UI_DIST / requested).resolve()
            try:
                target.relative_to(UI_DIST.resolve())
            except ValueError:
                return json_error(self, 404, "route not found")
            if not target.is_file() and "." not in Path(requested).name:
                target = UI_DIST / "index.html"
            if target.is_file():
                data = target.read_bytes()
                self.send_response(200)
                self.send_header("Content-Type", mimetypes.guess_type(str(target))[0] or "application/octet-stream")
                self.send_header("Content-Length", str(len(data)))
                self.end_headers()
                self.wfile.write(data)
                return
        json_error(self, 404, "route not found")

    def do_POST(self) -> None:
        try:
            body = self.read_body()
            parsed = urllib.parse.urlparse(self.path)
            parts = [part for part in parsed.path.split("/") if part]
            if len(parts) == 4 and parts[:2] == ["api", "runs"] and parts[3] == "messages":
                response = queue_message(parts[2], body.get("text"), body.get("recipient", "foreman"))
                return self.send_json(202, response)
            if parsed.path == "/api/chat":
                text = body.get("text")
                if not isinstance(text, str) or not 1 <= len(text.strip()) <= 2000:
                    return json_error(self, 400, "text must contain 1 to 2000 characters")
                message_id = str(uuid.uuid4())
                append_chat_event("user", "sent", text.strip(), message_id=message_id, recipient="codex")
                threading.Thread(
                    target=foreman_chat_turn,
                    args=(text.strip(), message_id),
                    daemon=True,
                    name="ai-builder-foreman-chat",
                ).start()
                return self.send_json(202, {"message_id": message_id, "status": "sent"})
            if parsed.path == "/api/plan":
                task, lead = body.get("task"), body.get("lead", "auto")
                if not isinstance(task, str) or not 1 <= len(task.strip()) <= 2000:
                    return json_error(self, 400, "task must contain 1 to 2000 characters")
                if not isinstance(lead, str) or lead.lower() not in LEADS:
                    return json_error(self, 400, "lead is invalid")
                repo = validate_repo(body.get("repo"))
                response = start_job([panel_python(), str(BUILDER_PATH), "plan", task.strip(), "--repo", str(repo), "--lead", lead.lower()], "plan", repo)
                # Record only after accepted dispatch — rejected plans never write history.
                record_project(repo)
                return self.send_json(202, response)
            if parsed.path == "/api/build":
                repo = validate_repo(body.get("repo"))
                plan_id = body.get("plan_id")
                if not isinstance(plan_id, str):
                    return json_error(self, 400, "plan_id must be UUID-shaped")
                try:
                    plan_for(repo, plan_id)
                except ValueError as exc:
                    return json_error(self, 400, str(exc))
                except FileNotFoundError as exc:
                    return json_error(self, 404, str(exc))
                except TimeoutError as exc:
                    return json_error(self, 410, str(exc))
                except RuntimeError as exc:
                    return json_error(self, 409, str(exc))
                response = start_job([panel_python(), str(BUILDER_PATH), "build", "--from-plan", "--plan-id", plan_id, "--repo", str(repo)], "build", repo, plan_id)
                return self.send_json(202, response)
            if parsed.path == "/api/control":
                action = body.get("action")
                if action not in {"pause", "resume", "replan", "grade_now", "ask_worker"}:
                    return json_error(self, 400, "unsupported control action")
                if action in {"pause", "resume"}:
                    return json_error(self, 409, f"{action} is not supported by the CLI worker process yet")
                return json_error(self, 409, f"{action} needs an approved job packet and is not available yet")
            if parsed.path == "/api/settings/cloud-lock":
                value = body.get("enabled")
                if not isinstance(value, bool):
                    return json_error(self, 400, "enabled must be boolean")
                return self.send_json(200, set_cloud_lock(value))
        except PanelConflict as exc:
            return json_error(self, 409, str(exc))
        except RuntimeError as exc:
            return json_error(self, 409, "job already running")
        except ValueError as exc:
            return json_error(self, 400, str(exc))
        json_error(self, 404, "route not found")

    def do_DELETE(self) -> None:
        global _active_job
        if self.path != "/api/jobs/current":
            return json_error(self, 404, "route not found")
        with _job_lock:
            if not _active_job or _active_job["process"].poll() is not None:
                return json_error(self, 404, "no job running")
            job_id = _active_job["job_id"]
            process = _active_job["process"]
            if os.name == "nt":
                process.send_signal(signal.CTRL_BREAK_EVENT)
            else:
                process.terminate()
            return self.send_json(200, {"cancelled": True, "job_id": job_id})


def main() -> None:
    parser = argparse.ArgumentParser(description="Run the local AI Builder panel API.")
    parser.add_argument("--host", default="127.0.0.1")
    parser.add_argument("--port", default=8765, type=int)
    args = parser.parse_args()
    ThreadingHTTPServer((args.host, args.port), PanelHandler).serve_forever()


if __name__ == "__main__":
    main()
