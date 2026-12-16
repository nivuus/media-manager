# Tdarr: the flow, its plugins, deploying and re-evaluating

One flow, `OLED4K_norm_v6`, runs both production libraries. It is generated,
never edited in the UI: `stack/scripts/tdarr/build_flow_v6.py` writes
`stack/tdarr/flows/OLED4K_norm_v6.json`, and the build is reproducible (a
rebuild of an unchanged script leaves no diff).

## What the flow does

Compatibility first, size second:

- **Video** — kept when HEVC or H264 and under the bitrate guard (video
  stream: 1080p > 20 Mbps, 1440p/4K > 35 Mbps re-encode). The guard is two
  steps: the overall bitrate first (free, and it can only overstate the
  video), then, only above it, the Local plugin `checkVideoStreamBitrate`
  sums the video packets with ffprobe. Until 2026-12 the overall figure alone
  decided: a film whose 22 audio tracks made 20 of its 22 Mbit/s was
  re-encoded, stayed above 20, and would have been re-encoded at every
  requeue. Tags cannot give the video bitrate (see statistics tags below).
  Anything else is re-encoded to HEVC: NVENC on `NvencNode`, QSV on
  `MyInternalNode` (`checkNodeHardwareEncoder` picks per node), libx265 if the
  GPU encode fails. HDR10 mastering metadata survives both encoders
  (verified with ffprobe on output files). Dolby Vision is re-encoded as
  HDR10: the RPU is lost.
- **Audio** — every audio language gets one loudness-normalised AAC stereo
  track at 48 kHz, titled `AAC 2.0 (normalized)`, and exactly one audio track
  is flagged default (the stereo track of the primary language — the language
  of the first default track; a file with no default at all gets one on its
  primary track). Decided by the Local plugin `ensureStereoPerLanguage`,
  which groups tracks by their language tag whatever it is; commentary and
  audio description are recognised by disposition flags (set from the title
  by `flagAccessoryAudio` when a release left them out).
  A language counts as covered without our track only when its *primary*
  track (its default, else its first) already is AAC stereo: any stereo AAC
  of the language used to do, so a secondary stereo AAC track (an unflagged
  commentary, or a stereo mix behind a 5.1 main track) stood in for the main
  mix: 40 files in December 2026 had a language covered that way only.
  The primary language is read from the default track, ours included: read
  from the source tracks only, it changed once a first run had moved the
  default onto our track, and the next run moved the default to the first
  source's language. From 2026-10-07 to 2026-12-10 that turned 326 files,
  nearly all French by default, to another language on their second pass;
  310 still in that state were set back with `mkvpropedit` from the job
  reports' before/after probes (plan and previous state in
  `/var/lib/nivuus/backups/media-manager-default-audio-repair-2026-12-10.json`).
  The tests now check that a second run on the plugin's own output changes
  nothing.
- **Audio languages** — before the stereo step, every path keeps only the
  household languages (`keepLanguages`, `fre`) and the work's original
  language, read from Radarr (`movie.originalLanguage`, matched by the movie
  folder) or Sonarr (`series.originalLanguage`, by the series folder): an
  English film keeps French and English, a French film loses its English dub,
  an anime keeps Japanese and French. Within a kept language only the best
  main track stays (most channels first, then lossless/DTS-HD MA, DTS, E-AC3,
  AC3, AAC: ranked codec first, a FLAC 2.0 downmix beat its own DTS-HD 7.1 on
  John Carter, 2026-12-16), and a Quebec dub (`variantTitles`) goes when a France dub exists.
  Commentary and audio description of a kept language always stay; our own
  AAC stereo tracks are never counted as duplicates. Nothing is removed when
  the work is unknown to Radarr/Sonarr or when no track carries its original
  language (970 of 7,319 files in December 2026, mostly untagged or mis-tagged
  tracks: Doctor Who tagged German). Languages are compared through the ICU
  names Node ships (`Intl.DisplayNames`), so `fre`, `fra`, `fr` and `fr-CA`
  all read French. An unreachable or unconfigured Radarr/Sonarr fails the job:
  the nodes need `RADARR_URL`/`RADARR_API_KEY`/`SONARR_URL`/`SONARR_API_KEY`
  (compose). `flagAccessoryAudio` runs first and flags, from their title,
  audio description and commentary tracks that carry no disposition flag:
  682 of 992 audio-description tracks had none, and the "best main track"
  rule would have kept one instead of the film mix. It only ever adds a flag,
  in memory. Decided 2026-12-15 (owner): ~0.5 TB of duplicate/Quebec tracks
  and ~0.2 TB of other languages; the AAC stereo track stays at 256k.
- **Kept file** — on the compatibility path the file goes through
  `Begin Command → keepPrimaryVideo → setAsideUnreadableSubtitles →
  flagAccessoryAudio → keepAudioLanguages → ensureStereoPerLanguage →
  clearStaleStatisticsTags → Execute`: a copy of
  every stream
  plus the audio fix, or nothing at all when the file is already right
  (`Already Compatible`). On the encode path the audio fix rides in the same
  ffmpeg pass as the video.
- **Secondary video** — `keepPrimaryVideo` drops every video stream but the
  first (cover images excepted), on the encode path and, since 2026-12, on
  the compatibility path too (5 files had kept two). A Dolby Vision profile 7
  enhancement layer, or an alternate 1080p version bundled with a 4K one,
  used to be encoded into a useless second video track.
- **Statistics tags** — mkvmerge writes per-track statistics (`BPS`,
  `NUMBER_OF_BYTES`, `_STATISTICS_*`) as ordinary tags, and ffmpeg copies a
  source stream's tags onto every stream mapped from it. A re-encoded stream
  kept its source's figures: an added AAC track claimed the 4.2 Mbit/s of its
  TrueHD source, an NVENC video the 24.7 Mbit/s of the remux it came from.
  `clearStaleStatisticsTags`, just before every Execute, deletes them on the
  streams whose codec is not `copy`. Files written before 2026-12 keep the
  stale tags until they are rewritten; nothing in the flow reads them any
  more (`mkvpropedit --add-track-statistics-tags` would recompute them, at
  the cost of reading each file whole).
- **DTS sources are decoded core-only** for the stereo downmix
  (`-core_only:<index> 1`). FFmpeg's DTS decoder switches from fltp to s32p on
  the last frame of some tracks; ffmpeg rebuilds the filter graph for that one
  frame, a fresh loudnorm turns a lone silent frame into NaN and the AAC
  encoder fails the job seconds before the end (4 films, October 2026,
  reproduced on the last 120 s of each). The original DTS track is copied
  untouched. A DTS-HD MA track without a core (rare) would fail visibly.
- **Subtitles ffmpeg cannot read** — Matroska WebVTT (`S_TEXT/WEBVTT`) has no
  codec in FFmpeg, which only knows the WebM IDs `D_WEBVTT/*` (checked on
  release/7.1, release/8.0 and master in October 2026, so no upgrade fixes it).
  Copied through ffmpeg, such a track makes the muxer refuse the header and
  the job fails ("Subtitle codec 0 is not supported"). `setAsideUnreadableSubtitles`
  takes those tracks out of every ffmpeg command and lists their track IDs in
  the flow variable `unreadableSubtitleTracks`; after ffmpeg, `checkFlowVariable`
  sends a non-empty list to `runCli`, where mkvmerge (shipped in the node
  image) copies the tracks back from the original. 20 files of the library
  carry such tracks (October 2026).
- **Failures are failures** — a CPU fallback that fails too, an output whose
  duration is not within 99.5–100.5 % of the original (`compareFileDurationRatio`),
  or an output below 5 % of its size ends the job in `transcodeError` (no
  `err1` edge, `failFlow`). Nothing routes a failure to "keep the original" as
  a success.

Plugin logic is tested outside Tdarr: `tests/tdarr_plugins.test.cjs` and
`tests/tdarr_stream_plugins.test.cjs` (part of `make test`, shared harness in
`tests/tdarr_harness.cjs`) drive the real `plugin()` entry points; the
ffprobe measure runs against a stand-in ffprobe, and against the real one
when ffmpeg is installed.
`tests/test_tdarr_flow.py` walks the generated graph: no path reaches ffmpeg
without setting subtitles aside, and no path replaces an original without the
restore check, the duration guard and the size guard, in that order; every
path to ffmpeg drops secondary video and clears stale statistics; no file is
sent to the encoder on its overall bitrate alone.

## Versions are pinned, on purpose

The server and both nodes run the same exact image tag, `3.10.00`
(`docker-compose.yml`), and `deploy_tdarr.py` turns `pluginAutoUpdate` off
(`GLOBAL_SETTINGS`). The flow is built against the Community flow plugins of
one release; with `latest` the server moved 2.94 → 3.00 → 3.01 in October and
on to 3.10 in November with nothing in this repository changing, and the
plugin auto-update rewrites the code of every flow step on its own.

`3.10.00` is the release production was running when the pin was set: on
2026-11-30 the `3.10.00` tags of `ghcr.io/haveagitgat/tdarr` and
`tdarr_node` resolved to the same digests as the images of the running
containers (`sha256:98137b69…` and `sha256:36ef414f…`). Deploying the pin
recreates the three containers (their image reference changes) on the same
images. Tags on ghcr.io can be re-pushed; the digest is the reference if a
pulled image ever looks different.

Tdarr's internal server/node updater is inert in Docker unless
`enableDockerAutoUpdater=true` is set, which it is not. The server runs with
`inContainer=false` (since the first compose file; Tdarr's own compose uses
`true`), so it does not know it is in Docker: its auto-update is off by
configuration (`[AutoUpdate] Auto update not enabled` at every start), not by
that detection. With `inContainer=false` and `openBrowser` at its default,
the server tried to open a browser at every start — the `No such file or
directory (os error 2)` logged right after `Tdarr_WebUI running`; reproduced
on throwaway containers, gone with `openBrowser=false`, now set.
`inContainer=true` would fix it too, but it also switches the server from its
bundled ffmpeg to `tdarr-ffmpeg`: a separate change, not made.

## Logs

The server and node logs are bind-mounted (`tdarr/logs/server`, `node`,
`node-nvenc`); before 2026-12 they lived in the container and every recreate
erased them. The server log is where node deregistrations and files dropped
from staging ("in limbo for 300 s") show; a job's own log is its report under
`tdarr/server/Tdarr/DB2/JobReports/`. Six jobs interrupted mid-ffmpeg in
December were the Windows VM starting (its hooks stop the nodes) and a host
reboot; each file went through a later job successfully. `CCExtractor not working` at start is the image's
(a missing shared library); closed-caption scanning is off, so nothing uses it.

To move to a new release: change the three tags together, release the
package, deploy, run `deploy_tdarr.py --apply`, then a canary requeue
(`requeue_outdated.py --match`) before the rest.

## Failures are watched from Home Assistant

Tdarr's own error notifications are off. The Home Assistant package
`packages/tdarr.yaml` (in the home-manager config, not in this repository)
reads the statistics document through `/api/v2/cruddb` every 5 minutes —
`table3Count` is the number of files in "Transcode error", `table1Count` the
queue — and notifies the phone when the error count goes up or when Tdarr has
not answered for 30 minutes. A restart, which passes through `unavailable`,
never alerts.

## Why the audio was rebuilt everywhere (2026-10-07)

The previous plugin, `addNormalizedStereo`, wrote its track from `0:a:0`
only, whatever its language (3,731 multilingual files had a stereo track in
one language), flagged it default without clearing the existing default
(4,762 files with two), added a second one on the encode path when one was
already there, and — loudnorm resampling to 192 kHz with nothing bringing it
back — wrote every track as AAC at **96 kHz** (4,935 of 4,935). Its failures
were swallowed: ffmpeg failing returned the input unchanged, as a success.
Every one of those tracks is non-compliant for `ensureStereoPerLanguage`,
which drops and rebuilds it; the legacy French title is how it recognises
them.

## Deploying a flow or plugin change

```bash
python3 stack/scripts/tdarr/build_flow_v6.py         # in the checkout, after editing it
# ...commit, then deploy the stack (install hook / nivuus update), then on the host:
# A compose change (environment, volumes) is NOT applied by the update: the
# activate hook never touches an existing container (the libvirt hooks own the
# nodes). Recreate them by hand, Windows VM off, one service at a time:
cd /opt/nivuus/media-manager
docker compose up -d --no-deps tdarr     # then tdarr-node, tdarr-node-nvenc
cd /opt/nivuus/media-manager/scripts/tdarr
python3 deploy_tdarr.py                              # dry run
python3 deploy_tdarr.py --apply                      # syncs node plugins first
python3 requeue_outdated.py --match "Some Title" --apply   # canary, one path at a time
python3 requeue_outdated.py --apply                        # the rest
```

Order matters when the flow needs something new from the nodes' environment
(`keepAudioLanguages` needs the Radarr/Sonarr URL and keys and fails the job
without them): recreate both nodes first, then `deploy_tdarr.py --apply`. A
node left on its old environment fails every job the new flow gives it.

Retiring a plugin and replacing the flow are not atomic: the install hook
removes the old plugin, the nodes receive the new bundle, and until
`deploy_tdarr.py --apply` runs the old flow still names the old plugin. A job
started in that window fails with `Plugin does not exist: ...` (seen on
2026-10-07 for three files, originals untouched); requeue those files once
the flow is deployed.

`requeue_outdated.py` reads the server database next to it, so it runs from
the deployed copy (or with `--db`); from a checkout it has no database.

`deploy_tdarr.py` talks to the server API (`/api/v2/cruddb`,
`/api/v2/alter-worker-limit`), never to its SQLite file: the server keeps
flows, libraries and nodes in memory, and a direct write is ignored or
overwritten. It upserts the flow, points the production libraries at it,
removes `SAMPLE*` test libraries and every flow no library uses, and sets
`NODE_LIMITS`. Tdarr's own daily backups are under
`tdarr/server/Tdarr/Backups/`.

**A flow change re-evaluates nothing by itself.** Tdarr keeps each file's
verdict; 102 files above the bitrate guard and 10 AV1 files stayed untouched
for weeks because they were processed before the guard existed. Always run
`requeue_outdated.py` after deploying: it requeues the production libraries,
files due for re-encoding first, and a file already as required only costs a
health check.

Local plugins reach the nodes through `nodePlugins.Zip`. On 3.10.00 neither a
restart nor the hour rebuilds it, whatever the UI text says: on 2026-12-10 it
was still dated 11-30 after the three containers were recreated with two new
plugins on disk. `POST /api/v2/sync-plugins` (the UI's "Sync node plugins")
re-zips and pushes it to the nodes ("Emitted plugin sync for 2 node(s)").
A node running a flow that names a plugin it lacks fails the job, so
`deploy_tdarr.py` syncs before it upserts the flow whenever the archive is
older than the plugins, and stops if the archive is not rebuilt. If it stops,
look for `Error zipping plugins folder` in the server log: the server (PUID) must be able to read the whole
`Plugins` tree. Directories laid by the old `copytree`-based install were
root-owned 0750 and blocked it from 2026-08-28 to 2026-10-07; `safe_copy.py`
lays new ones 0755 but, by design, never re-stamps an existing directory.

## Worker limits

`NvencNode` runs 2 GPU transcode workers, matching its `cpus: 2`; it ran 5,
mostly full-file remuxes that only added an audio track. `MyInternalNode`
follows its hourly schedule (scheduler on). Limits live in the server
database and survive restarts; change them through `deploy_tdarr.py`
(`NODE_LIMITS`) so the repository stays the reference.
