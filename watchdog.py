"""Local, dependency-free process watchdog for AI Builder workers and installers."""

import argparse
import datetime as dt
import json
import os
import subprocess
from pathlib import Path


STATES = {
    "STARTING", "WORKING", "WAITING_FOR_INPUT", "WAITING_FOR_PERMISSION",
    "WAITING_FOR_NETWORK", "WAITING_FOR_DEPENDENCY", "BLOCKED", "STALLED",
    "COMPLETE", "FAILED",
}


def now_iso():
    return dt.datetime.now().isoformat(timespec="seconds")


def read_json(path, default):
    try:
        return json.loads(Path(path).read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError):
        return default


def write_json(path, value):
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    temporary = path.with_suffix(path.suffix + ".tmp")
    temporary.write_text(json.dumps(value, indent=2, sort_keys=True) + "\n", encoding="utf-8")
    temporary.replace(path)


def is_alive(pid):
    if not pid:
        return False
    if os.name == "nt":
        probe = subprocess.run(
            ["tasklist", "/FI", f"PID eq {int(pid)}", "/NH"],
            text=True, stdout=subprocess.PIPE, stderr=subprocess.DEVNULL,
            encoding="utf-8", errors="replace", check=False,
        )
        return str(int(pid)) in probe.stdout
    try:
        os.kill(int(pid), 0)
    except ProcessLookupError:
        return False
    except PermissionError:
        return True
    return True


def fingerprint(path):
    path = Path(path)
    if not path.exists():
        return {"path": str(path), "exists": False}
    stat = path.stat()
    item = {
        "path": str(path), "exists": True, "directory": path.is_dir(),
        "mtime_ns": stat.st_mtime_ns,
    }
    if path.is_file():
        item["size"] = stat.st_size
    else:
        try:
            item["entry_count"] = sum(1 for _ in path.iterdir())
        except OSError:
            item["entry_count"] = None
    return item


def observe(state_file, worker, pid, targets=(), progress_paths=(), wait_reason=None,
            stall_seconds=180, timestamp=None):
    """Persist and return an evidence-backed worker/installer state snapshot."""
    if wait_reason and wait_reason not in STATES:
        raise ValueError(f"Unknown wait reason: {wait_reason}")
    timestamp = timestamp or now_iso()
    previous = read_json(state_file, {})
    target_signals = [fingerprint(path) for path in targets]
    progress_signals = [fingerprint(path) for path in progress_paths]
    alive = is_alive(pid)
    target_complete = bool(target_signals) and all(signal["exists"] for signal in target_signals)
    signal_key = json.dumps({"targets": target_signals, "progress": progress_signals}, sort_keys=True)
    progressed = bool(previous) and previous.get("signal_key") != signal_key
    first = not previous
    last_progress = timestamp if first or progressed else previous.get("last_progress_at", timestamp)
    elapsed = max(
        0,
        (dt.datetime.fromisoformat(timestamp) - dt.datetime.fromisoformat(last_progress)).total_seconds(),
    )

    if target_complete:
        state = "COMPLETE"
        reason = "Required launcher/artifact is present."
    elif not alive:
        state = "FAILED"
        reason = "Watched process exited before the required artifact appeared."
    elif first:
        state = "STARTING"
        reason = "Process is alive; waiting for the first meaningful progress signal."
    elif progressed:
        state = "WORKING"
        reason = "Observed log or artifact movement."
    elif elapsed >= stall_seconds:
        state = "STALLED"
        reason = f"No log/artifact movement for {int(elapsed)} seconds."
    elif wait_reason:
        state = wait_reason
        reason = "Process is alive but the required artifact is not ready."
    else:
        state = "WORKING"
        reason = "Process is alive; no specific wait reason was supplied."

    snapshot = {
        "time": timestamp,
        "worker": worker,
        "state": state,
        "reason": reason,
        "pid": int(pid) if pid else None,
        "process_alive": alive,
        "last_progress_at": last_progress,
        "seconds_since_progress": round(elapsed, 1),
        "targets": target_signals,
        "progress_paths": progress_signals,
        "telemetry": {"cpu": "not available in stdlib watchdog", "network": "inferred only from log/artifact movement"},
        "signal_key": signal_key,
    }
    write_json(state_file, snapshot)
    return snapshot


def main():
    parser = argparse.ArgumentParser(description="Record a local AI Builder worker watchdog snapshot.")
    parser.add_argument("--state-file", required=True)
    parser.add_argument("--worker", required=True)
    parser.add_argument("--pid", required=True, type=int)
    parser.add_argument("--target", action="append", default=[])
    parser.add_argument("--progress-path", action="append", default=[])
    parser.add_argument("--wait-reason", choices=sorted(STATES - {"STALLED", "COMPLETE", "FAILED", "STARTING", "WORKING"}))
    parser.add_argument("--stall-seconds", type=int, default=180)
    args = parser.parse_args()
    print(json.dumps(observe(
        args.state_file, args.worker, args.pid, args.target, args.progress_path,
        args.wait_reason, args.stall_seconds,
    ), indent=2))


if __name__ == "__main__":
    main()
