# Request to playable: where the time goes

Measured on the reference host on 2026-12-14, over the last 60 to 120 days of
Seerr requests and Radarr/Sonarr history. Re-measure before changing any of
the settings below: each one trades speed against something.

## The happy path: 5 to 10 minutes

| Step | Time | Why |
|---|---|---|
| Seerr → Radarr/Sonarr → search | 2.6–4.6 s measured (was ~70–100 s, see Internet Archive) | Search on add; Radarr waits for the slowest indexer |
| Grab → AllDebrid ready | seconds when cached | A release AllDebrid already holds is ready at once |
| AllDebrid → Downloads | ~4 min for 30 GB | RDTClient saturates the line (~120 MB/s measured) |
| RDTClient done → import | ≤ 1 min | `checkForFinishedDownloadInterval` 1 min, hardlink import |
| Import → Plex | immediate | Radarr/Sonarr `PlexServer` connection, on download and upgrade |
| Import → Seerr "available" | ≤ 1 min (was ≤ 5) | Seerr job `plex-recently-added-scan`, set by hand (below) |

The tails were the problem, not the happy path.

## Delay profile: French releases skip the wait

Both apps' default delay profile holds torrent releases back 120 min after
publication, so that a better release can turn up first. That made the delay
the largest latency in the chain: new episodes and new films were grabbed at
120 to 134 min after publication, MULTi/VFF releases included.

`hooks/delay_profile.py` (run by the activate hook) keeps the 120 min but lets
a release scoring `FRENCH_FLOOR` (180) or more skip it. 180 takes **both**
French signals of `stack/recyclarr/recyclarr.yml`: the parsed audio language
(`French` +100) and a French tag in the title (`MULTI/FRENCH` +100), an
English track (−20) allowed. One signal alone waits, because each misfires:
the title format matches a bare `MULTI` (an international MULTi REMUX scored
80 without any French language parsed) and the language parser guesses
("VO.MULTiSUBS" scored 100). That matters because the first release taken is
final for the language: the profiles stop upgrading at score 3. Over 60 days
most French grabs scored 200–201 (790 of them), so they skip the wait. The
test derives the floor from `recyclarr.yml`: change a score there and the
test says so.

The bypass only fires for the profile's **preferred protocol**
(`DelaySpecification.cs`: `score >= minimum && isPreferredProtocol`). Sonarr's
default profile preferred usenet while every indexer is a torrent site, so the
hook sets `preferredProtocol: torrent` on both apps.

## Internet Archive disabled in Prowlarr

Disabled by hand on 2026-12-14 (Prowlarr indexer 22, not in this repository:
the indexers live in Prowlarr's database). It answered every search in ~69 s
on average, for 412 queries and 0 grabs in 14 days, and every Radarr search
waits for its slowest indexer: that was the ~100 s between a Seerr request and
its grab. A full Radarr search (`GET /api/v3/release?movieId=`) now takes
2.6–4.6 s. Check `GET /api/v1/indexerstats` before re-enabling it, or before
adding any indexer: an average response time in tens of seconds costs every
request that much.

## Fake releases fail at once (failDownloads)

Every "removing + blocklist" in `reset-error.log` that came three to four
days after its grab was a finished download holding an executable (episodes
named `….[MeGusta].exe`, `….[ETHEL].exe`): Radarr/Sonarr recognised it at
import but, with the indexer setting `failDownloads` empty, only warned, and
the row sat import-blocked until reset-error's 72 h rule.
`hooks/fail_downloads.py` (activate hook) sets `failDownloads` to
Executables + Potentially Dangerous on every indexer: the app marks such a
download failed at once (`RejectedImportService`), blocklists it and, with
`autoRedownloadFailed`, searches again. Prowlarr's sync keeps the field (it
only writes the fields it manages; verified with a forced
`ApplicationIndexerSync`). An indexer added later gets it at the next
activate.

## reset-error every hour

Most imports that came more than 6 h after their grab (12 of 16 films, 25 of
41 episodes) happened at the 06:00 run: finished downloads waiting for
reset-error's manual import, not slow downloads. The timer is now hourly
(`systemd/media-manager-reset-error.timer`). The same cadence clears a fake
the apps cannot recognise as an executable within the hour (seen: a ".zip"
folder holding an extensionless Windows executable): Sonarr reports "No files
found are eligible for import" with the download on disk, which
`queue_policy` rule 1c already blocklists. A failing run now alerts
(`OnFailure=`) every hour while the cause lasts, instead of once a day.

**Rejected: removing grabs stuck at 0 %.** RDTClient reports
`RdSize × RdProgress` as the bytes done, and `RdProgress` reads 0 on torrents
AllDebrid already finished but that wait for one of RDTClient's 8 local
download slots: a rule on "no byte after N hours" would blocklist healthy
releases. RDTClient's `TorrentLifetime` was rejected too: it counts from the
moment the torrent was added whatever its progress, and its error state
reaches Radarr/Sonarr as a warning, not a failure. A grab the client reports
in error is already removed after reset-error's 6 h grace (rule 4).

## Settings changed by hand, not by the package

- **Seerr `plex-recently-added-scan`** every minute (`0 * * * * *`) instead
  of every 5, set on 2026-12-14 in `overseerr/settings.json` with Seerr
  stopped (its API refuses writes, see CLAUDE.md). A fresh install keeps
  Seerr's 5-minute default.
- **Prowlarr's Internet Archive indexer disabled**, below.

## Not changed, on purpose

- `update-wanted` stays daily (07:00): searching the missing list is what
  burns the indexers' API quotas.
- A release AllDebrid does not hold cached cannot be told apart before the
  grab: AllDebrid's magnet upload says `ready` only after the grab.
