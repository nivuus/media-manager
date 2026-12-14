#!/usr/bin/env python3
"""Radarr's and Sonarr's default delay profile: no wait for a French release.

The default profile holds every torrent release back 120 minutes after it is
published, so that a better one can turn up and the first grab is not
replaced an hour later. Measured over 30 days, that delay was the largest
latency in the whole request chain: new episodes and new films were grabbed
at 120-134 minutes after publication, MULTi/VFF releases included, while the
rest of the chain (search, debrid, download, import) takes minutes.

The wait only earns its keep for a release we would want to replace. One
that already carries French audio is what the language policy is after, so
it is taken at once; any other still waits. Radarr and Sonarr express that
as "bypass if above custom format score": `DelaySpecification` accepts at
once when `score >= minimumCustomFormatScore` AND the release uses the
profile's PREFERRED protocol. Sonarr's default profile prefers usenet while
every indexer here is a torrent site, so the bypass would never fire there:
the preferred protocol is set to torrent too.

FRENCH_FLOOR asks for BOTH French signals of stack/recyclarr/recyclarr.yml:
the parsed audio language (`French`, +100) and a French tag in the title
(`MULTI/FRENCH`, +100), an English track (-20) allowed: 180. One signal
alone is not enough. The title format fires on a bare `MULTI`, which also
names releases without any French track (seen: an international "MULTi"
REMUX, no French language parsed, scored 80), and the language parser guesses
(seen: "VO.MULTiSUBS", scored 100). Once taken, such a release is final:
the profiles stop upgrading at score 3. tests/test_delay_profile.py derives
the floor from recyclarr.yml, so a change to the scores there fails the
test instead of silently moving the floor.

Applied on every activate: this is policy, like the Recyclarr scores, not a
default a user may have changed. Only the default profile (no tags) is
touched; a tagged profile is someone's deliberate exception.
"""
import time
import urllib.request

from arr_config import APPS, call, wait_ready

FRENCH_FLOOR = 180
PREFERRED_PROTOCOL = "torrent"

# The fields this step owns; the rest of the profile is sent back unchanged.
WANTED = {
    "preferredProtocol": PREFERRED_PROTOCOL,
    "bypassIfAboveCustomFormatScore": True,
    "minimumCustomFormatScore": FRENCH_FLOOR,
}


def default_profile(profiles):
    """The profile without tags, which applies to every series or movie not tagged."""
    for profile in profiles or []:
        if isinstance(profile, dict) and not profile.get("tags"):
            return profile
    return None


def configure(keys, opener=urllib.request.urlopen, clock=time.monotonic,
              sleep=time.sleep):
    """Apply WANTED to each app's default delay profile. Returns progress messages.

    An app without an API key, or without a default profile, is reported and
    left alone. Raises arr_config.ArrConfigError when an app does not answer
    or refuses the change.
    """
    messages = []
    for app, (base, variable) in APPS.items():
        key = keys.get(variable, "")
        if not key:
            messages.append(f"{app}: no API key ({variable}), delay profile not set")
            continue
        wait_ready(base, key, opener, clock, sleep)
        profile = default_profile(call(base, key, "GET", "delayprofile", opener=opener))
        if profile is None or "id" not in profile:
            messages.append(f"{app}: no default delay profile, left as is")
            continue
        if all(profile.get(field) == value for field, value in WANTED.items()):
            continue
        call(base, key, "PUT", f"delayprofile/{profile['id']}",
             {**profile, **WANTED}, opener=opener)
        messages.append(f"{app}: releases scoring {FRENCH_FLOOR} or more (French audio)"
                        f" skip the {profile.get('torrentDelay')} min torrent delay")
    return messages
