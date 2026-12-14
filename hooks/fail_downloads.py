#!/usr/bin/env python3
"""Fail a download at once when it holds an executable: every indexer's failDownloads.

Fake releases are a steady part of what the public indexers return: an
episode named like the real one whose download holds `<title>.exe`. Radarr
and Sonarr recognise it at import (ImportRejectionReason.ExecutableFile /
DangerousFile) but, with the indexer setting `failDownloads` empty, only
WARN: the row then sat import-blocked until reset-error's 72-hour rule, so a
new episode stayed missing for three to four days (measured: every
"removing + blocklist" of a `.exe` release in reset-error.log, 2026-11/12).
With the setting on, RejectedImportService marks the download failed on the
spot; `autoRedownloadFailed` blocklists it and searches again, within the
minute.

The setting is per indexer. The indexers are created by Prowlarr's app sync,
which only writes the fields it manages and keeps the others ("Retain user
fields not-affiliated with Prowlarr", Applications/Radarr/Radarr.cs), so the
value set here survives the syncs. An indexer added to Prowlarr later gets
it at the next activate.

The values are the apps' FailDownloads enum (Executables = 0,
PotentiallyDangerous = 1), checked against the field's own selectOptions:
an option the app does not offer is never sent. Values already selected,
such as Sonarr's user-defined extensions, are kept. `forceSave` stores the
change without the indexer test, which would fail the step whenever one
tracker is down.
"""
import time
import urllib.request

from arr_config import APPS, call, wait_ready

FIELD = "failDownloads"
WANTED = (0, 1)  # FailDownloads.Executables, FailDownloads.PotentiallyDangerous


def wanted_value(field):
    """The field's value with WANTED added, or None when nothing is missing."""
    offered = {option.get("value") for option in field.get("selectOptions") or []}
    current = list(field.get("value") or [])
    missing = [value for value in WANTED if value in offered and value not in current]
    return sorted(current + missing) if missing else None


def configure(keys, opener=urllib.request.urlopen, clock=time.monotonic,
              sleep=time.sleep):
    """Turn failDownloads on for every indexer of each app. Returns progress messages.

    Raises arr_config.ArrConfigError when an app does not answer or refuses
    the change.
    """
    messages = []
    for app, (base, variable) in APPS.items():
        key = keys.get(variable, "")
        if not key:
            messages.append(f"{app}: no API key ({variable}), failDownloads not set")
            continue
        wait_ready(base, key, opener, clock, sleep)
        changed = []
        for indexer in call(base, key, "GET", "indexer", opener=opener) or []:
            fields = indexer.get("fields") or []
            field = next((f for f in fields if f.get("name") == FIELD), None)
            value = wanted_value(field) if field else None
            if value is None:
                continue
            sent = [{**f, "value": value} if f is field else f for f in fields]
            call(base, key, "PUT", f"indexer/{indexer['id']}?forceSave=true",
                 {**indexer, "fields": sent}, opener=opener)
            changed.append(indexer.get("name", str(indexer["id"])))
        if changed:
            messages.append(f"{app}: downloads holding an executable now fail at once"
                            f" ({len(changed)} indexers)")
    return messages
