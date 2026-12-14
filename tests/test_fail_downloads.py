#!/usr/bin/env python3
"""Every indexer's failDownloads (hooks/fail_downloads.py).

Against a fake HTTP opener only: the reference host runs the production
Radarr/Sonarr on the loopback, and nothing here may reach them.

- an indexer without the two options gets them, saved with forceSave and
  every other field and property sent back unchanged;
- a value already selected (Sonarr's user-defined extensions) is kept;
- an indexer already set is not written again, and nothing is said;
- an option the app does not offer is never sent;
- an indexer without the field is left alone;
- an app without an API key is reported and never called;
- an app refusing the change fails by name.

Run: python3 tests/test_fail_downloads.py
"""
import io
import json
import pathlib
import sys
import urllib.error

REPO = pathlib.Path(__file__).resolve().parents[1]
sys.path.insert(0, str(REPO / "hooks"))

import arr_config  # noqa: E402
import fail_downloads  # noqa: E402

failures = []


def check(label, got, want):
    if got != want:
        failures.append(f"{label}: got {got!r}, want {want!r}")


RADARR, SONARR = (arr_config.APPS[app][0] for app in ("radarr", "sonarr"))
KEYS = {"RADARR_API_KEY": "rk", "SONARR_API_KEY": "sk"}
OPTIONS = [{"value": 0, "name": "Executables"}, {"value": 1, "name": "Potentially Dangerous"}]


def indexer(iid, value=(), options=OPTIONS, with_field=True):
    fields = [{"name": "baseUrl", "value": f"http://prowlarr:9696/{iid}/"},
              {"name": "minimumSeeders", "value": 1}]
    if with_field:
        fields.append({"name": "failDownloads", "value": list(value),
                       "type": "select", "selectOptions": options})
    return {"id": iid, "name": f"Tracker {iid} (Prowlarr)", "enableRss": True,
            "priority": 25, "tags": [], "implementation": "Torznab", "fields": fields}


class FakeArr:
    """Answers (method, url) from a table; records (method, url, key, body)."""

    def __init__(self, answers):
        self.answers = answers
        self.calls = []

    def __call__(self, request, timeout=None):
        key = (request.get_method(), request.full_url)
        body = json.loads(request.data) if request.data else None
        self.calls.append((*key, request.get_header("X-api-key"), body))
        if key not in self.answers:
            raise AssertionError(f"unexpected call: {key}")
        answer = self.answers[key]
        if isinstance(answer, Exception):
            raise answer
        return io.BytesIO(json.dumps(answer).encode() if answer is not None else b"")


def arrs(radarr_indexers, sonarr_indexers, extra=None):
    answers = {}
    for base, indexers in ((RADARR, radarr_indexers), (SONARR, sonarr_indexers)):
        answers[("GET", f"{base}/api/v3/system/status")] = {"version": "6"}
        answers[("GET", f"{base}/api/v3/indexer")] = indexers
        for i in indexers:
            answers[("PUT", f"{base}/api/v3/indexer/{i['id']}?forceSave=true")] = i
    answers.update(extra or {})
    return answers


def puts(fake):
    return {url: body for method, url, _, body in fake.calls if method == "PUT"}


def field_value(body):
    return next(f["value"] for f in body["fields"] if f["name"] == "failDownloads")


def configure(fake, keys=KEYS):
    return fail_downloads.configure(keys, opener=fake, sleep=lambda s: None)


# --- Empty: both options added, saved without the indexer test -------------
fake = FakeArr(arrs([indexer(9), indexer(22)], [indexer(9)]))
messages = configure(fake)
sent = puts(fake)
check("empty: one PUT per indexer, forceSave", sorted(sent), sorted([
    f"{RADARR}/api/v3/indexer/9?forceSave=true",
    f"{RADARR}/api/v3/indexer/22?forceSave=true",
    f"{SONARR}/api/v3/indexer/9?forceSave=true"]))
body = sent[f"{RADARR}/api/v3/indexer/22?forceSave=true"]
check("empty: both options", field_value(body), [0, 1])
check("empty: every other property sent back as it was",
      {k: v for k, v in body.items() if k != "fields"},
      {k: v for k, v in indexer(22).items() if k != "fields"})
check("empty: every other field sent back as it was",
      [f for f in body["fields"] if f["name"] != "failDownloads"],
      [f for f in indexer(22)["fields"] if f["name"] != "failDownloads"])
check("empty: each app called with its own key",
      {(url.split("/api")[0], key) for _, url, key, _ in fake.calls},
      {(RADARR, "rk"), (SONARR, "sk")})
check("empty: one message per app, counting indexers",
      [("2 indexers" in messages[0]), ("1 indexers" in messages[1])], [True, True])

# --- A value already selected is kept ---------------------------------------
sonarr_options = OPTIONS + [{"value": 2, "name": "User Defined Extensions"}]
fake = FakeArr(arrs([], [indexer(9, value=[2], options=sonarr_options)]))
configure(fake)
check("kept: user-defined extensions stay selected",
      field_value(puts(fake)[f"{SONARR}/api/v3/indexer/9?forceSave=true"]), [0, 1, 2])

# --- Already set: nothing written, nothing said -----------------------------
fake = FakeArr(arrs([indexer(9, value=[0, 1])], [indexer(9, value=[1, 0])]))
check("set: no message", configure(fake), [])
check("set: no PUT", puts(fake), {})

# --- An option the app does not offer is never sent -------------------------
fake = FakeArr(arrs([indexer(9, options=OPTIONS[:1])], []))
configure(fake)
check("offered only: executables alone",
      field_value(puts(fake)[f"{RADARR}/api/v3/indexer/9?forceSave=true"]), [0])

# --- An indexer without the field is left alone -----------------------------
fake = FakeArr(arrs([indexer(9, with_field=False)], []))
check("no field: no message", configure(fake), [])
check("no field: no PUT", puts(fake), {})

# --- No key: reported, never called -----------------------------------------
fake = FakeArr(arrs([indexer(9)], [indexer(9)]))
messages = configure(fake, {"RADARR_API_KEY": "rk"})
check("no key: sonarr never called",
      [c for c in fake.calls if c[1].startswith(SONARR)], [])
check("no key: named", any("SONARR_API_KEY" in m for m in messages), True)

# --- Refused: raises, named -------------------------------------------------
url = f"{RADARR}/api/v3/indexer/9?forceSave=true"
refused = urllib.error.HTTPError(url, 400, "Bad Request", {},
                                 io.BytesIO(b'[{"errorMessage": "no"}]'))
fake = FakeArr(arrs([indexer(9)], [], {("PUT", url): refused}))
try:
    configure(fake)
    check("refused: raises", "no error", "ArrConfigError")
except arr_config.ArrConfigError as exc:
    check("refused: names the indexer", "indexer/9" in str(exc), True)

if failures:
    print("\n".join(failures))
    sys.exit(1)
print("test_fail_downloads: OK")
