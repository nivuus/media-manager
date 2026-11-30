#!/usr/bin/env python3
"""Lingarr's API-only configuration (hooks/lingarr_setup.py), against a fake
HTTP opener speaking Lingarr 1.5.0's API: onboarding only when Lingarr asks
for it, the chat template set on each LocalAI translation service only while
it is still Lingarr's default, and an unreachable Lingarr reported
by name after the readiness deadline instead of hanging or passing.

Run: python3 tests/test_lingarr_setup.py
"""
import io
import json
import pathlib
import sys
import urllib.error

REPO = pathlib.Path(__file__).resolve().parents[1]
sys.path.insert(0, str(REPO / "hooks"))

import lingarr_setup  # noqa: E402

failures = []


def check(label, got, want):
    if got != want:
        failures.append(f"{label}: got {got!r}, want {want!r}")


class FakeLingarr:
    """Answers (method, path) from a table and records every request body."""

    def __init__(self, answers):
        self.answers = answers
        self.calls = []

    def __call__(self, request, timeout=None):
        path = request.full_url.removeprefix(lingarr_setup.BASE_URL)
        key = (request.get_method(), path)
        body = json.loads(request.data) if request.data else None
        self.calls.append((key, body))
        if key not in self.answers:
            raise AssertionError(f"unexpected Lingarr call: {key}")
        answer = self.answers[key]
        if isinstance(answer, Exception):
            raise answer
        return io.BytesIO(json.dumps(answer).encode() if answer is not None else b"")


DEFAULT = json.dumps(lingarr_setup.DEFAULT_TEMPLATE, separators=(",", ":"))
OURS = json.dumps(lingarr_setup.TEMPLATE, separators=(",", ":"))
SETTINGS = "/api/translationservice/1/settings"
SET = ("PUT", SETTINGS)


def lingarr(onboarding, template, services=None):
    """Lingarr 1.5.0: provider settings belong to a translation service."""
    if services is None:
        services = [{"id": 1, "provider": "localai", "name": "LocalAI / Ollama",
                     "position": 0}]
    return FakeLingarr({
        ("GET", "/api/version"): {"currentVersion": "1.5.0"},
        ("GET", "/api/auth/authenticated"): {"requiresOnboarding": onboarding},
        ("POST", "/api/auth/onboarding"): None,
        ("GET", "/api/translationservice"): services,
        ("GET", SETTINGS): {lingarr_setup.TEMPLATE_KEY: template,
                            "local_ai_endpoint": "http://ollama:11434"},
        SET: None,
    })


# --- What each stored template value leads to ----------------------------
check("empty template is set", lingarr_setup.template_action(""), "set")
check("missing template is set", lingarr_setup.template_action(None), "set")
check("Lingarr's default is set", lingarr_setup.template_action(DEFAULT), "set")
check("ours is kept", lingarr_setup.template_action(OURS), "keep")
check("an edited one is the operator's",
      lingarr_setup.template_action(json.dumps(
          {**lingarr_setup.DEFAULT_TEMPLATE, "temperature": 0.2})), "custom")
check("unparsable is the operator's", lingarr_setup.template_action("{oops"), "custom")
check("the template only adds reasoning_effort to the default",
      {k: v for k, v in lingarr_setup.TEMPLATE.items() if k != "reasoning_effort"},
      lingarr_setup.DEFAULT_TEMPLATE)

# --- Fresh Lingarr: onboarding, then the template on the LocalAI service ---
fake = lingarr(onboarding=True, template=DEFAULT)
messages = lingarr_setup.configure(opener=fake, sleep=lambda s: None)
check("fresh: onboarding with auth off",
      [body for (key, body) in fake.calls if key == ("POST", "/api/auth/onboarding")],
      [{"enableUserAuth": "false"}])
check("fresh: template written to the service, one key per call",
      [body for (key, body) in fake.calls if key == SET],
      [{"key": lingarr_setup.TEMPLATE_KEY, "value": OURS}])
check("fresh: the retired global settings API is never called",
      [key for (key, _) in fake.calls if key[1].startswith("/api/setting/")], [])
check("fresh: two messages", len(messages), 2)

# --- Already configured: no write at all ----------------------------------
fake = lingarr(onboarding=False, template=OURS)
messages = lingarr_setup.configure(opener=fake, sleep=lambda s: None)
check("configured: no onboarding, no write",
      [key for (key, _) in fake.calls if key[0] in ("POST", "PUT")], [])
check("configured: silent", messages, [])

# --- Edited in the UI: left alone, and said ------------------------------
fake = lingarr(onboarding=False, template='{"model":"{model}"}')
messages = lingarr_setup.configure(opener=fake, sleep=lambda s: None)
check("custom: no write", [key for (key, _) in fake.calls if key == SET], [])
check("custom: said", any("customised" in m for m in messages), True)

# --- Only other providers: nothing written, and said ----------------------
fake = lingarr(onboarding=False, template=DEFAULT,
               services=[{"id": 2, "provider": "deepl", "name": "DeepL", "position": 0}])
messages = lingarr_setup.configure(opener=fake, sleep=lambda s: None)
check("no LocalAI service: no settings read or written",
      [key for (key, _) in fake.calls if "/settings" in key[1]], [])
check("no LocalAI service: said", any("no LocalAI" in m for m in messages), True)

# --- Lingarr refuses the write: the activation fails by name ---------------
fake = lingarr(onboarding=False, template=DEFAULT)
fake.answers[SET] = urllib.error.HTTPError(
    lingarr_setup.BASE_URL + SETTINGS, 400, "Bad Request", None, None)
try:
    lingarr_setup.configure(opener=fake, sleep=lambda s: None)
    check("refused write: raises", "returned", "raised")
except lingarr_setup.LingarrSetupError as exc:
    check("refused write: names the call", SETTINGS in str(exc), True)

# --- Never answers: fails by name once the deadline has passed ------------
now = [0.0]
fake = FakeLingarr({("GET", "/api/version"): urllib.error.URLError("refused")})
try:
    lingarr_setup.configure(opener=fake, clock=lambda: now[0],
                            sleep=lambda s: now.__setitem__(0, now[0] + s))
    check("unreachable: raises", "returned", "raised")
except lingarr_setup.LingarrSetupError as exc:
    check("unreachable: names the endpoint", "/api/version" in str(exc), True)
check("unreachable: polled until the deadline, not once",
      len(fake.calls), lingarr_setup.READY_TIMEOUT // lingarr_setup.READY_INTERVAL + 1)

if failures:
    print("\n".join(failures))
    sys.exit(1)
print("test_lingarr_setup: OK")
