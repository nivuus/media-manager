# Recyclarr — the language policy as code

Service `recyclarr` (`stack/docker-compose.recyclarr.yml`, included by
`docker-compose.yml`), image `ghcr.io/recyclarr/recyclarr:9`, configuration in
`stack/recyclarr/`. It syncs once a day at midnight in the container's `TZ`
(`server.schedule.cron` in `settings.yml`).

Since v9 the image is a long-running server, not a cron wrapper. It needs
`RECYCLARR_API_KEY` (at least 32 characters) or it does not start; the install
hook generates one into the `.env` (64 hex characters, kept for good, filled
again if emptied). The key guards the server's HTTP API on port 7982, which
this stack does not publish; `docker compose exec recyclarr recyclarr ...`
uses it without being told. The server validates `recyclarr.yml` and
`settings.yml` when it starts and refuses to start on any error, so with
`restart: always` a broken edit shows up as a restart loop and no sync — check
`docker compose logs recyclarr` after changing either file.

## What it manages, and what it does not

`recyclarr.yml` reproduces the policy described in CLAUDE.md ("Both quality
profiles carry the language policy"), score for score, on both profiles of
both instances. Before it was installed (2026-10-07), a preview sync against
the reference host reported **no change** for formats and profiles, and the
first real sync adopted the nine existing formats without modifying them.

- **Managed:** the custom formats (`stack/recyclarr/custom-formats/<app>/*.json`,
  declared as local resource providers in `settings.yml`), their scores in the
  `1080p` and `4K` profiles, `min_format_score`, `upgrade.until_score`.
  `reset_unmatched_scores` is on: a format scored by hand in the UI and absent
  from `recyclarr.yml` goes back to 0 at the next sync.
- **Managed since 2026-12-16:** each profile's qualities and cutoff
  (`qualities`, `upgrade.until_quality`). Radarr and Sonarr compare the
  quality tier before the format score, so every source of one resolution
  (Remux, Blu-ray, WEB, HDTV) shares one group: an English-only Blu-ray used
  to outrank a French WEB-DL of the same resolution, and the French file was
  then refused as "Not an upgrade" (Le Sifflet, 4K, 2026-12-16). Resolution
  still comes first; within it, language decides. Trade-off: a French WEB-DL
  is never replaced by a French Remux or Blu-ray, since both sit in the
  cutoff group. A quality absent from a list is disallowed.
- **Not managed:** quality definitions (sizes), media naming. Recyclarr leaves
  alone what the YAML does not mention.

To change the policy, edit `recyclarr.yml` (or a JSON file) in this repository.
An edit made in the Radarr/Sonarr UI is reverted the next day.

**A package update restarts Recyclarr when its configuration changed.** The v9
server syncs with the configuration it loaded, and `recyclarr sync` only
hands it a job: the 1.8.2 update laid new quality profiles, and two syncs 2
minutes later reported success with the old ones. The documented
once-a-minute YAML reload did not happen, and `settings.yml` (which declares
the local custom formats) needs a restart by the documentation anyway. The
activate hook (`hooks/recyclarr_reload.py`) hashes `recyclarr.yml`,
`settings.yml` and `custom-formats/`, compares with
`/opt/nivuus/media-manager/.recyclarr-config.sha256`, and restarts a
*running* container when they differ. The new configuration then applies at
the next sync (midnight); run `recyclarr sync` to apply it now. A file edited
by hand on the host is not seen until the next update: restart the service
yourself (`docker compose restart recyclarr`). Adding TRaSH
guide formats changes what gets grabbed: make that change on purpose, in its
own commit, after a `--preview`.

## Keeping cinema recordings out

Three layers, added on 2026-10-07 after HDCAM/HDTS files (HushRips, RZP) and
a `.exe` fake had reached the library or the queue:

- **The profiles' qualities.** CAM, TELESYNC, TELECINE, WORKPRINT, DVDSCR,
  REGIONAL and DVD-R are refused. Everything from SDTV to 1080p is allowed in
  the `1080p` profiles of both instances: the cutoff is unchanged, so an SD or
  720p file is only a fallback that gets upgraded. Managed in `recyclarr.yml`
  since 2026-12-16: a quality absent from a `qualities` list is refused.
- **The release name** (`recyclarr.yml`). TRaSH guide formats at -10000 in
  all four profiles: `FR LQ`, `LQ`, `LQ (Release Title)` (groups known for
  retagged cams and fakes) and, Radarr only, `Line/Mic Dubbed` (theatre
  audio). They catch what the quality parser takes for WEB/HDRip.
- **When to search.** `minimumAvailability: released` on every Radarr movie
  and on both Radarr servers in Seerr (`overseerr/settings.json`, edited with
  the container stopped). With `inCinemas`, a search can only find recordings
  and fakes.

## Commands

From `/opt/nivuus/media-manager`, never with an explicit `-f`:

```bash
docker compose exec -t recyclarr recyclarr sync --preview   # what would change
docker compose exec recyclarr recyclarr sync                # apply now
```

`--preview` needs the `-t`: without a TTY the change tables are not printed,
and an empty output reads like "no change" when it is not.

## Things that bit once

- `./recyclarr` is **both** the tracked configuration (laid by the install
  copy, root-owned 0644) **and** Recyclarr's state (`state/`: trash_id →
  service id mappings, written by the service). The directory itself therefore
  belongs to PUID:PGID (`hooks/data_dirs.py`). Mounting it read-only fails at
  start with `Access to the path '/config/state' is denied`.
- The tracked files used to deploy as 0640 (root's umask 027 copied from the
  checkout), unreadable by the service: `safe_copy` now writes git's modes
  (0644/0755) whatever the umask.
- The image is pinned to the major (`:9`): a Recyclarr major changes the
  config schema or the container (v8 renamed `quality_profiles` under
  `custom_formats` to `assign_scores_to` and removed
  `replace_existing_custom_formats`; v9 kept the YAML but dropped
  `CRON_SCHEDULE` for `server.schedule.cron` and made `RECYCLARR_API_KEY`
  mandatory). Read the upgrade guide before moving to `:10`.
- **Moving from `:8` to `:9` on a live host needs one manual gesture.** The
  activate hook only creates services that have no container, and the
  updater (`mqtt-system-agent`) follows the running container's tag, so after
  the package update the old `:8` container keeps running against the new
  `settings.yml` — and v8 rejects it (`Property 'server' not found`), so its
  syncs fail until it is recreated. From `/opt/nivuus/media-manager`:
  `docker compose up -d --no-deps recyclarr`. A `sync --preview` of the v9
  configuration against the reference host's Radarr and Sonarr reported
  `changes: none` on both (2026-12-01).
- v9 keeps the v8 `state/` mappings where they are (checked on a copy of the
  deployed directory, 2026-12-01); the `configs/` and `includes/` folders v8
  created are no longer made, and are harmless if left.
- It reads `RADARR_API_KEY`/`SONARR_API_KEY` from its environment at creation.
  The activate hook therefore creates it only after the key harvest (see
  `KEY_CONSUMERS` in `hooks/activate.py`).
