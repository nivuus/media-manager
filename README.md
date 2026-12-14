# media-manager

A Docker-based media automation platform for movies and TV shows — from a user
request to a file in the Plex library, with AllDebrid downloads, subtitles
from Bazarr's providers and hardware transcoding.

It is packaged as a **Nivuus package** (`nivuus.dev/v1`): the
[installer](https://github.com/nivuus/installer) embeds it in its ISO and
deploys it in two automated phases. A handful of steps still need a human
afterwards — see "Configuration" and "Maintenance" below.

## Data flow

```
User request (Seerr :5055)
    ↓
Search (Prowlarr :9696 → indexers via FlareSolverr)
    ↓
Download (RDTClient :6500 → AllDebrid)
    ↓
Organize (Radarr :7878 · Sonarr :8989)
    ↓
Transcode (Tdarr :8265-8266, optional)
    ↓
Subtitles (Bazarr :6767 → providers)
    ↓
Library (Plex, monitored by Tautulli :8181)
```

## Installation

```bash
cd ~/Projects/Nivuus/packages/installer/installer
PACKAGE_REPOS="$HOME/Projects/Nivuus/packages/media-manager" sudo -E make build-iso
```

The export uses `git archive HEAD`: **only committed files travel**. A file
left uncommitted does not exist as far as the installer is concerned.

| Phase | When | What it does |
|---|---|---|
| `install` | On the target filesystem | Copies `stack/` to `/opt/nivuus/media-manager`, renders `.env`, places the six maintenance units |
| `activate` | After the reboot, network up | Starts every service that has no container yet (never a blanket `up -d`), harvests the Radarr/Sonarr/Prowlarr API keys, arms the `reset-error` and `update-wanted` timers (`cleanup` ships but stays unarmed — see "Maintenance") |

There is no `resolve` phase: the package is `tier: userspace` — it declares no
kernel parameter, no module and no hugepage, so there is nothing to resolve.
A machine without `/dev/dri` is not refused either; Plex and Tdarr fall back to
software transcoding.

On a machine that is already installed, run the `install` phase directly:

```bash
echo '{"package":{},"hw":{},"answers":{"media_root":"/media/data","nvenc_node":false}}' \
  | sudo python3 hooks/install.py --phase install --root /
```

An existing `.env` is **never overwritten** — missing variables are appended,
existing values and comments are left alone.

## Install without the Nivuus installer

For a plain Debian or Ubuntu host that already runs Docker Engine with the
compose v2 plugin. Docker is checked, never installed: if it is missing,
`install.sh` stops and prints https://docs.docker.com/engine/install/.

```bash
git clone https://github.com/nivuus/media-manager && cd media-manager
sudo ./standalone/install.sh --media-root /srv/media --jellyfin
# options: --transcode-dir, --timezone, --home-assistant, --music-dir,
#          --apollo-url, --seerr-bind, --no-start   (see --help)
```

It runs the same `hooks/install.py` the installer runs (stack copied to
`/opt/nivuus/media-manager`, `.env` rendered at mode 0600 and never
overwritten, data directories owned by PUID/PGID 1000), then:

- creates the library directories and Seerr's data directory with the right owner;
- enables the `launcher` profile (Music Assistant, discovery), and `jellyfin`
  or `home-assistant` if asked, and publishes Seerr on the LAN
  (`SEERR_BIND=0.0.0.0`; unset it stays on 127.0.0.1, as under the installer);
- starts Radarr, Sonarr, Prowlarr and Seerr, harvests their API keys
  (`standalone/standalone.py harvest`, the stand-in for the installer's
  `activate` phase: Radarr, Sonarr, Prowlarr, Seerr, Tautulli; Bazarr's stays
  manual), then starts everything.

**Maintainerr has no authentication** (anyone who can reach port 6246 can delete
media) and `install.sh` publishes it on the LAN so the TV can use it
(`MAINTAINERR_BIND=0.0.0.0`). Restrict it with a firewall to your LAN, or pass
`--maintainerr-bind 127.0.0.1`. Seerr has its own login.

`.env.example` documents every variable, for a hand-made install. The hook
also places the systemd maintenance units; arming them is the installer's
`activate` phase, so on a standalone host run
`sudo systemctl enable --now media-manager-reset-error.timer media-manager-update-wanted.timer`.
Open ports are your firewall's business: Maintainerr and the *arr UIs have no
authentication. A reverse proxy (Pomerium, Caddy) is optional and out of scope.

## Launcher stack

`stack/docker-compose.launcher.yml` adds what the Nivuus Launcher (Android TV)
needs: Music Assistant and a discovery service (profile `launcher`), Jellyfin
(profile `jellyfin`, same libraries as Plex, read-only), Home Assistant
(profile `home-assistant`). The discovery service announces `_nivuus._tcp` and
serves `/.well-known/nivuus.json`: see `docs/launcher-discovery.md`, which also
documents Apollo, the external Windows game-streaming prerequisite.

## Repository layout

| Path | What it is |
|---|---|
| `nivuus-package.yaml` | The manifest. `tier: userspace`, no `claims`, no `requires` |
| `wizard.yaml` | The six questions the portal asks |
| `hooks/` | `install.py`, `activate.py` and their helpers (`data_dirs.py` creates the data directory of services that do not run as root) — stdlib only, they run on a minimal Debian |
| `stack/` | **The deployment directory, byte for byte.** Compose files, the two maintenance scripts (thin wrappers around `stack/maintenance/`), the Tdarr assets |
| `systemd/` | The two service/timer pairs that replace the crontab |
| `tests/` | 19 standalone suites, run by `make test` |

`stack/` being the deployment directory verbatim is what spares the `install`
hook a file list: from a git checkout it copies only the files git tracks
under `stack/` (the whole tree from a `git archive` export), never a `.env`,
and it fails rather than copy a symlink — so there is no list anyone can
forget to update alongside a new service, only files to commit.

## Configuration

`.env` is rendered by the `install` hook from the wizard answers and lives at
`/opt/nivuus/media-manager/.env`, mode 0600.

| Variable | Source | Example |
|---|---|---|
| `MEDIA_ROOT` | wizard | `/media/data` |
| `DOWNLOADS_DIR` · `MOVIES_DIR` · `TV_DIR` | **derived** from `MEDIA_ROOT` | `/media/data/Downloads` |
| `TRANSCODE_DIR` | wizard | `/media/backup/.transcode` |
| `COMPOSE_FILE` | `/dev/dri` present or not | `docker-compose.yml:docker-compose.qsv.yml` |
| `COMPOSE_PROFILES` | wizard (`nvenc_node`, `usenet`) | `nvenc` |
| `PLEX_CLAIM` | wizard (`plex_claim`, optional) | — |
| `VIDEO_GID` · `RENDER_GID` | target's `/etc/group` | `44` · `105` |
| `RADARR_API_KEY` · `SONARR_API_KEY` · `PROWLARR_API_KEY` | harvested by `activate` | — |
| `BAZARR_API_KEY` · `TAUTULLI_API_KEY` · `OVERSEERR_API_KEY` | **by hand**, Settings > General | — |

The three library directories are derived rather than asked: they are three
subdirectories of one mount point, and separating them is what silently
disabled hardlinks once — a 4.8 GB import went from seconds to 13 minutes, with
the space used twice until the 24h purge.

## Maintenance

Two systemd timers are shipped by the package, and `activate` arms both:

| Unit | Time | What it does |
|---|---|---|
| `media-manager-reset-error.timer` | 06:00 | Clears failed downloads, imports the completed-but-unimported ones |
| `media-manager-update-wanted.timer` | 07:00 | Searches a bounded, rotating slice of the missing backlog |

```bash
systemctl list-timers 'media-manager-*'
systemctl start media-manager-reset-error.service   # run one now
journalctl -u media-manager-reset-error.service -n 50
```

Disk cleanup is done by **Maintainerr**, with rules tiered on the free space
of `/data` (see CLAUDE.md, "Disk Cleanup"). `media_cleanup.py` and its timer
were retired; installing this release removes them from the host.

## Services

| Service | Port(s) | Description |
|---|---|---|
| **Seerr** | 5055 | Request portal (localhost unless `SEERR_BIND` is set) |
| **Maintainerr** | 6246 | Rule-based media cleanup, tiered on free disk space (LAN only, no authentication) |
| **Prowlarr** | 9696 | Indexer manager |
| **FlareSolverr** | — | Cloudflare bypass for indexers |
| **RDTClient** | 6500 | AllDebrid download client |
| **SABnzbd** | 8086 | Usenet download client, profile `usenet` (off by default) |
| **Radarr** | 7878 | Movie management |
| **Sonarr** | 8989 | TV show management |
| **Bazarr** | 6767 | Subtitle automation |
| **Tdarr** | 8265-8266 | Transcoding server |
| **Tdarr-Node** | — | QSV transcoding worker |
| **Tdarr-Node-NVENC** | — | NVIDIA worker, profile `nvenc` |
| **Plex** | 32400 | Media server (host network) |
| **Tautulli** | 8181 | Plex monitoring and statistics |
| **Music Assistant** | 8095, 8097 | Profile `launcher` (host network) |
| **Discovery** | 8098 | Profile `launcher`, mDNS `_nivuus._tcp` (host network) |
| **Jellyfin** | 8096 | Profile `jellyfin` |
| **Home Assistant** | 8123 | Profile `home-assistant` (host network) |

### Optional services

Two services sit behind Compose profiles and are off unless asked for.
`COMPOSE_PROFILES` in `.env` is a comma-separated list — `nvenc,usenet` turns
both on — and the `install` hook writes it from the wizard answers.

**SABnzbd is off on the reference host since 2026-08-28.** Its chain was never
finished: zero downloads in its history, no Newznab indexer in Prowlarr, and it
is registered as a download client in neither Radarr nor Sonarr — its Usenet
provider rejects the stored credentials on top of that. Turning it back on is
therefore **not** a matter of flipping the profile alone; it needs a valid
provider account, a Newznab indexer, and a download-client entry on both sides.
Its configuration is kept in `./sabnzbd` so none of the rest has to be redone.

### One instance per media type

One Radarr, one Sonarr, one Bazarr. The stack ran each of them as a
standard/4K pair until 2026-08-18, because Seerr routes a 4K request to a
*server* flagged `is4k` — there is no per-request quality profile. The pair was
dropped: both members shared a root folder and kept importing each other's
files, and only 18 of 856 movie folders ever held two versions. The 4K files
already in the library are kept — they sit outside the quality profile, so
Radarr and Sonarr leave them alone.

### No GPU claim, deliberately

The manifest declares no `claims:`. The `console` package claims the GPU
exclusively; an identical claim here would make the two mutually exclusive in
the engine's conflict check — while the NVENC Tdarr node is precisely designed
to *share* the card with the Windows VM, through `console`'s own libvirt hooks.

### Storage layout

```
$MEDIA_ROOT/
├── Downloads/      # temporary, shared by every download client
├── Movies/         # Radarr library
└── TV Shows/       # Sonarr library
```

Radarr and Sonarr mount `${MEDIA_ROOT}:/data` as a **single** bind mount, not
one per directory. Hardlinks only work inside one mount point — see the
`CLAUDE.md` note before changing it.

## Tests

```bash
make test
make test NIVUUS_INSTALLER_DIR=$HOME/Projects/Nivuus/packages/installer
```

The second form validates the manifest and the wizard with the engine's own
parser rather than the local re-check. That is the authoritative verification;
the local one exists so the repository stays testable on its own.

## Troubleshooting

```bash
cd /opt/nivuus/media-manager
docker compose ps
docker compose logs -f radarr
docker compose config              # validate the merged compose files
```

- **Indexers not syncing** — check Prowlarr's connection to FlareSolverr.
- **Downloads stuck on "waiting for download links"** — RDTClient's slots are
  saturated by hung downloads; `docker compose restart rdtclient`.
- **Transcoding errors** — check the node memory limits before the flow; see
  `CLAUDE.md`, "Tdarr resource limits".
- **No hardware transcoding** — check the running container, not the `.env`:
  `docker inspect -f '{{json .HostConfig.Devices}}' <container>`. A missing
  `/dev/dri` device means either `/dev/dri` was absent when `install` ran, or
  compose was invoked with an explicit `-f docker-compose.yml` instead of
  relying on `COMPOSE_FILE`, which silently drops the QSV overlay — see
  `CLAUDE.md`, "Container Updates".

## Auto-updates

Every service carries a `com.centurylinklabs.watchtower.enable: true` label,
kept for the name only — the updater reading it is `mqtt-system-agent`
(`packages/mqtt`, `src/features/updates/`), not Watchtower. Since its
2026-09-28 fix, it replays each container's own compose files and recreates
one service at a time with `--no-deps`, and never starts a container that is
currently stopped — an older version could still recreate a container with a
plain `up`, dropping the QSV overlay. See `CLAUDE.md`, "Container Updates",
before running a global `docker compose up -d` or `restart` by hand.

## License

[PolyForm Noncommercial 1.0.0](https://polyformproject.org/licenses/noncommercial/1.0.0) — see `LICENSE.md`.
