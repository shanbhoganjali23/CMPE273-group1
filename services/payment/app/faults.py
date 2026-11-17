"""Controlled fault state. Held in memory on purpose: faults expire automatically and reset on restart."""
import threading
import time

_lock = threading.Lock()
_state = {"mode": "none", "latencyMs": 0, "expires": 0.0}


def set_fault(mode: str, ttl: int, latency_ms: int | None):
    with _lock:
        if mode == "none":
            _state.update(mode="none", latencyMs=0, expires=0.0)
        else:
            _state.update(mode=mode, latencyMs=latency_ms or 0, expires=time.time() + ttl)


def current() -> dict:
    with _lock:
        if _state["mode"] != "none" and time.time() >= _state["expires"]:
            _state.update(mode="none", latencyMs=0, expires=0.0)
        return dict(_state)


def view() -> dict:
    s = current()
    remaining = max(1, int(round(s["expires"] - time.time()))) if s["mode"] != "none" else 1
    out = {"mode": s["mode"], "ttlSeconds": min(remaining, 300)}
    if s["mode"] == "latency":
        out["latencyMs"] = s["latencyMs"]
    return out
