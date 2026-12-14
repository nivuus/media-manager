#!/usr/bin/env python3
"""Radarr's and Sonarr's default delay profile (hooks/delay_profile.py).

Against a fake HTTP opener only: the reference host runs the production
Radarr/Sonarr on the loopback, and nothing here may reach them.

- FRENCH_FLOOR is derived from stack/recyclarr/recyclarr.yml: a release
  carrying both French signals (parsed language and title tag) reaches it,
  English track included; one signal alone does not;
- the default profile gets the bypass and the torrent preference, with every
  other field (the delays included) sent back unchanged;
- a profile already set is not written again, and nothing is said;
- a tagged profile is never touched;
- an app without an API key, or without a default profile, is reported;
- an app refusing the change fails by name.

Run: python3 tests/test_delay_profile.py
"""
import io
import json
import pathlib
import sys
import urllib.error

import yaml

REPO = pathlib.Path(__file__).resolve().parents[1]
sys.path.insert(0, str(REPO / "hooks"))

import arr_config  # noqa: E402
import delay_profile  # noqa: E402

failures = []


def check(label, got, want):
    if got != want:
        failures.append(f"{label}: got {got!r}, want {want!r}")


# --- The floor follows the Recyclarr scores ------------------------------
class RecyclarrLoader(yaml.SafeLoader):
    """SafeLoader that reads Recyclarr's `!env_var NAME` tag as the bare name."""


RecyclarrLoader.add_constructor("!env_var", lambda loader, node: loader.construct_scalar(node))
recyclarr = yaml.load((REPO / "stack/recyclarr/recyclarr.yml").read_text(),
                      Loader=RecyclarrLoader)
for app, section in (("radarr", recyclarr["radarr"]["radarr"]),
                     ("sonarr", recyclarr["sonarr"]["sonarr"])):
    for profile in ("1080p", "4K"):
        scores = {}
        for entry in section["custom_formats"]:
            for assigned in entry["assign_scores_to"]:
                if assigned["name"] == profile:
                    for trash_id in entry["trash_ids"]:
                        scores[trash_id] = assigned["score"]
        french = scores[f"nivuus-{app}-french"]
        title = scores[f"nivuus-{app}-multi-french-titre"]
        english = scores[f"nivuus-{app}-english"]
        others = sum(score for trash_id, score in scores.items()
                     if score > 0 and "french" not in trash_id)
        check(f"{app} {profile}: both French signals plus English is the floor",
              french + title + english, delay_profile.FRENCH_FLOOR)
        check(f"{app} {profile}: one French signal alone stays below the floor",
              max(french, title) + others < delay_profile.FRENCH_FLOOR, True)


RADARR, SONARR = (arr_config.APPS[app][0] for app in ("radarr", "sonarr"))
KEYS = {"RADARR_API_KEY": "rk", "SONARR_API_KEY": "sk"}


def profile(pid=1, tags=(), **fields):
    base = {"id": pid, "enableUsenet": True, "enableTorrent": True,
            "preferredProtocol": "usenet", "usenetDelay": 0, "torrentDelay": 120,
            "bypassIfHighestQuality": False, "bypassIfAboveCustomFormatScore": False,
            "minimumCustomFormatScore": 0, "order": 2147483647, "tags": list(tags)}
    base.update(fields)
    return base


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


def arrs(radarr_profiles, sonarr_profiles, extra=None):
    answers = {}
    for base, profiles in ((RADARR, radarr_profiles), (SONARR, sonarr_profiles)):
        answers[("GET", f"{base}/api/v3/system/status")] = {"version": "6"}
        answers[("GET", f"{base}/api/v3/delayprofile")] = profiles
        for p in profiles:
            answers[("PUT", f"{base}/api/v3/delayprofile/{p['id']}")] = p
    answers.update(extra or {})
    return answers


def puts(fake):
    return {url: body for method, url, _, body in fake.calls if method == "PUT"}


def configure(fake, keys=KEYS):
    return delay_profile.configure(keys, opener=fake, sleep=lambda s: None)


# --- As shipped by the apps: bypass set, delays and the rest unchanged ---
fake = FakeArr(arrs([profile(preferredProtocol="torrent")], [profile()]))
messages = configure(fake)
sent = puts(fake)
check("default: one PUT per app", sorted(sent),
      sorted([f"{RADARR}/api/v3/delayprofile/1", f"{SONARR}/api/v3/delayprofile/1"]))
sonarr_body = sent[f"{SONARR}/api/v3/delayprofile/1"]
check("default: sonarr now prefers torrents (the bypass needs it)",
      sonarr_body["preferredProtocol"], "torrent")
check("default: bypass on", sonarr_body["bypassIfAboveCustomFormatScore"], True)
check("default: floor", sonarr_body["minimumCustomFormatScore"],
      delay_profile.FRENCH_FLOOR)
check("default: every other field sent back as it was",
      {k: v for k, v in sonarr_body.items() if k not in delay_profile.WANTED},
      {k: v for k, v in profile().items() if k not in delay_profile.WANTED})
check("default: the torrent delay itself is kept", sonarr_body["torrentDelay"], 120)
check("default: each app called with its own key",
      {(url.split("/api")[0], key) for _, url, key, _ in fake.calls},
      {(RADARR, "rk"), (SONARR, "sk")})
check("default: one message per app, naming the delay",
      [("120 min" in m) for m in messages], [True, True])

# --- Already set: nothing written, nothing said --------------------------
done = profile(**delay_profile.WANTED)
fake = FakeArr(arrs([done], [done]))
check("set: no message", configure(fake), [])
check("set: no PUT", puts(fake), {})

# --- A tagged profile is someone's exception: only the default is touched -
tagged = profile(pid=2, tags=[5], order=1)
fake = FakeArr(arrs([tagged, profile()], [done]))
configure(fake)
check("tagged: untouched, the default written",
      sorted(puts(fake)), [f"{RADARR}/api/v3/delayprofile/1"])

# --- No default profile: reported, nothing written -----------------------
fake = FakeArr(arrs([tagged], [done]))
messages = configure(fake)
check("no default: nothing written", puts(fake), {})
check("no default: named", any("radarr" in m and "no default" in m for m in messages),
      True)

# --- No key: reported, never called --------------------------------------
fake = FakeArr(arrs([profile()], [profile()]))
messages = configure(fake, {"RADARR_API_KEY": "rk"})
check("no key: sonarr never called",
      [c for c in fake.calls if c[1].startswith(SONARR)], [])
check("no key: named", any("SONARR_API_KEY" in m for m in messages), True)

# --- Refused: raises, named ----------------------------------------------
refused = urllib.error.HTTPError(f"{RADARR}/api/v3/delayprofile/1", 400, "Bad Request",
                                 {}, io.BytesIO(b'[{"errorMessage": "no"}]'))
fake = FakeArr(arrs([profile()], [profile()],
                    {("PUT", f"{RADARR}/api/v3/delayprofile/1"): refused}))
try:
    configure(fake)
    check("refused: raises", "no error", "ArrConfigError")
except arr_config.ArrConfigError as exc:
    check("refused: names the endpoint", "delayprofile/1" in str(exc), True)

if failures:
    print("\n".join(failures))
    sys.exit(1)
print("test_delay_profile: OK")
