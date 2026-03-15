"""Run history management — saves and retrieves JSON audit logs."""

import json
import uuid
from pathlib import Path
from datetime import datetime, timezone

from .ssh import HostResult


def save_run(
    history_path: str | Path,
    commands: list[str],
    hosts: list[str],
    results: list[HostResult],
    total_duration: float,
) -> str:
    """
    Persist a run record to disk and return the run_id.

    Filename format: {YYYY-MM-DD}-{run_id}.json  (sortable by date)
    """
    history_dir = Path(history_path)
    history_dir.mkdir(parents=True, exist_ok=True)

    run_id = str(uuid.uuid4())
    now = datetime.now(tz=timezone.utc)
    date_str = now.strftime("%Y-%m-%d")

    serialized_results = []
    for host_result in results:
        serialized_results.append(
            {
                "host": host_result.host,
                "success": host_result.success,
                "error": host_result.error,
                "duration": round(host_result.duration, 3),
                "commands": [
                    {
                        "command": cr.command,
                        "stdout": cr.stdout,
                        "stderr": cr.stderr,
                        "exit_code": cr.exit_code,
                        "duration": round(cr.duration, 3),
                        "success": cr.success,
                    }
                    for cr in host_result.results
                ],
            }
        )

    record = {
        "run_id": run_id,
        "timestamp": now.isoformat(),
        "commands": commands,
        "hosts": hosts,
        "total_duration": round(total_duration, 3),
        "total_hosts": len(hosts),
        "succeeded": sum(1 for r in results if r.success),
        "failed": sum(1 for r in results if not r.success),
        "results": serialized_results,
    }

    filename = history_dir / f"{date_str}-{run_id}.json"
    filename.write_text(json.dumps(record, indent=2))
    return run_id


def list_runs(history_path: str | Path, limit: int = 20) -> list[dict]:
    """
    Return a list of recent run records (newest first), up to `limit` entries.
    Only the summary fields are returned (not per-host results).
    """
    history_dir = Path(history_path)
    if not history_dir.exists():
        return []

    files = sorted(history_dir.glob("*.json"), reverse=True)
    runs: list[dict] = []

    for f in files[:limit]:
        try:
            data = json.loads(f.read_text())
            # Return a lightweight summary
            runs.append(
                {
                    "run_id": data.get("run_id", ""),
                    "timestamp": data.get("timestamp", ""),
                    "commands": data.get("commands", []),
                    "hosts": data.get("hosts", []),
                    "total_duration": data.get("total_duration", 0.0),
                    "total_hosts": data.get("total_hosts", 0),
                    "succeeded": data.get("succeeded", 0),
                    "failed": data.get("failed", 0),
                    "_file": str(f),
                }
            )
        except Exception:
            continue

    return runs


def load_run(history_path: str | Path, run_id: str) -> dict | None:
    """Load full details of a run by its ID."""
    history_dir = Path(history_path)
    if not history_dir.exists():
        return None

    for f in history_dir.glob(f"*-{run_id}.json"):
        try:
            return json.loads(f.read_text())
        except Exception:
            return None

    return None
