import threading
import time

_lock = threading.Lock()
_state = {"mode": "none", "expires": 0.0}


def set_fault(mode: str, ttl: int):
    with _lock:
        _state.update(mode=mode, expires=time.time() + ttl if mode != "none" else 0.0)


def paused() -> bool:
    with _lock:
        if _state["mode"] == "pause" and time.time() >= _state["expires"]:
            _state.update(mode="none", expires=0.0)
        return _state["mode"] == "pause"


def view() -> dict:
    p = paused()
    remaining = max(1, int(round(_state["expires"] - time.time()))) if p else 1
    return {"mode": "pause" if p else "none", "ttlSeconds": min(remaining, 300)}
