"""Ordered local queue that lets a terminal command return before the bulb confirms it."""

from __future__ import annotations

import json
import subprocess
import sys
import time
import uuid
from collections.abc import Callable
from pathlib import Path
from typing import Any

from . import backend

# A job is {"label", "device", "command": "set"|"fade", "values", "queued_at"}.
Job = dict[str, Any]
MAX_AGE = 120.0  # Never surprise someone by applying a command left over from much earlier.


def _directory() -> Path:
    return backend.data_home() / "queue"


def _failure_path() -> Path:
    return backend.data_home() / "last-failure.json"


def add(job: Job) -> None:
    directory = _directory()
    backend._private_dir(directory)
    # The name orders the queue; the suffix only keeps simultaneous writers apart.
    backend._atomic(directory / f"{time.time_ns():020d}-{uuid.uuid4().hex}.json", {**job, "queued_at": time.time()})


def start_worker() -> None:
    subprocess.Popen([sys.executable, "-m", "cync_cli", "--drain-queue"], start_new_session=True,
                     stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)


def clear() -> None:
    for path in _directory().glob("*.json"):
        path.unlink(missing_ok=True)


def drain(run: Callable[[Job], None]) -> None:
    """Run queued jobs in order. Later callers wait here, so nothing overtakes the queue."""
    with backend._lock(backend.data_home() / "queue.lock"):
        while (job := _take_next()) is not None:
            try:
                if time.time() - job["queued_at"] > MAX_AGE:
                    raise backend.BackendError("EXPIRED", "It waited too long and was not sent.")
                run(job)
            except Exception as exc:
                # A cancelled job was replaced or stopped on purpose.
                if getattr(exc, "code", "") != "CANCELLED":
                    backend._atomic(_failure_path(), {"label": job["label"], "message": getattr(exc, "message", str(exc))})


def take_failure() -> dict[str, str] | None:
    path = _failure_path()
    try:
        failure = json.loads(path.read_text())
    except (OSError, ValueError):
        return None
    path.unlink(missing_ok=True)
    return failure


def _take_next() -> Job | None:
    waiting: list[tuple[Path, Job]] = []
    for path in sorted(_directory().glob("*.json")):
        try:
            job = json.loads(path.read_text())
        except FileNotFoundError:
            continue  # `cync stop` cleared it.
        while waiting and _replaces(job, waiting[-1][1]):
            waiting.pop()[0].unlink(missing_ok=True)
        waiting.append((path, job))
    if not waiting:
        return None
    path, job = waiting[0]
    path.unlink(missing_ok=True)
    return job


def _settles(values: dict[str, Any]) -> set[str]:
    """Which parts of the light this job decides. Off leaves the bulb's remembered look alone."""
    if values.get("on") is False or values.get("brightness") == 0:
        return {"power"}
    parts = set()
    if values.keys() & {"on", "toggle"}:
        parts.add("power")
    if values.keys() & {"brightness", "brightness_step", "restore_brightness"}:
        parts |= {"power", "brightness"}
    if values.keys() & {"rgb", "white"}:
        parts.add("look")
    return parts


def _replaces(new: Job, old: Job) -> bool:
    """True when running `old` first could not change where `new` leaves the light."""
    if new["device"] != old["device"] or new["command"] != "set" or new["values"].keys() & {"toggle", "brightness_step"}:
        return False
    return _settles(old["values"]) <= _settles(new["values"])
