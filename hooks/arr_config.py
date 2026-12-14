#!/usr/bin/env python3
"""The HTTP side of the settings the activate hook applies to Radarr and Sonarr.

Recyclarr manages quality profiles and custom formats only; the settings it
cannot reach (recycle_bin.py, delay_profile.py) go through the apps' own API,
with this client. Standard library only: the hook runs on the host's python3.
"""
import json
import time
import urllib.error
import urllib.request

# App -> (base URL on the host, .env variable holding its API key).
APPS = {
    "radarr": ("http://127.0.0.1:7878", "RADARR_API_KEY"),
    "sonarr": ("http://127.0.0.1:8989", "SONARR_API_KEY"),
}

READY_TIMEOUT = 300
READY_INTERVAL = 5


class ArrConfigError(RuntimeError):
    """An app did not come up, or refused a setting."""


def call(base, key, method, path, body=None, opener=urllib.request.urlopen):
    """One API v3 call; the decoded JSON reply, or None for an empty one."""
    data = None if body is None else json.dumps(body).encode()
    request = urllib.request.Request(
        f"{base}/api/v3/{path}", data=data, method=method,
        headers={"Content-Type": "application/json", "X-Api-Key": key})
    try:
        with opener(request, timeout=30) as response:
            text = response.read().decode()
    except urllib.error.HTTPError as exc:
        # The validation errors Radarr/Sonarr return are the useful part.
        detail = exc.read().decode(errors="replace")[:500]
        raise ArrConfigError(f"{method} {base}/api/v3/{path}: {exc}: {detail}") from exc
    except (urllib.error.URLError, OSError) as exc:
        raise ArrConfigError(f"{method} {base}/api/v3/{path}: {exc}") from exc
    try:
        return json.loads(text) if text else None
    except ValueError as exc:
        raise ArrConfigError(f"{method} {base}/api/v3/{path}: not JSON") from exc


def wait_ready(base, key, opener=urllib.request.urlopen, clock=time.monotonic,
               sleep=time.sleep):
    """Poll system/status until the app answers, or raise after READY_TIMEOUT."""
    deadline = clock() + READY_TIMEOUT
    while True:
        try:
            return call(base, key, "GET", "system/status", opener=opener)
        except ArrConfigError:
            if clock() >= deadline:
                raise
            sleep(READY_INTERVAL)
