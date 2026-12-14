# Launcher discovery

What the Nivuus Launcher (Android TV) finds on the LAN, and how. The `launcher`
profile of `stack/docker-compose.launcher.yml` runs the `discovery` service.

## Contract (schema version 1)

1. mDNS service type `_nivuus._tcp`, instance name `DISCOVERY_NAME`
   (default `Nivuus`), port `DISCOVERY_PORT` (default `8098`), TXT records
   `v=1` and `path=/.well-known/nivuus.json`.
2. `GET http://<host>:<port><path>` returns this JSON (`Content-Type:
   application/json`). No authentication, **no secret, no token**: only what
   each service answers anonymously.

```json
{
  "schema": "nivuus-discovery",
  "schema_version": 1,
  "generated_at": "2026-12-14T20:00:00Z",
  "name": "Nivuus",
  "services": [
    {"name": "Plex", "kind": "plex", "url": "http://192.168.1.10:32400", "version": "1.42.2.10156"},
    {"name": "Apollo", "kind": "apollo", "url": "https://192.168.1.50:47990", "version": null}
  ]
}
```

| Field | Type | Meaning |
|---|---|---|
| `schema` | string, always `nivuus-discovery` | |
| `schema_version` | integer | Bumped on a breaking change. A client reads `1` and ignores unknown fields. |
| `generated_at` | string, UTC, `YYYY-MM-DDThh:mm:ssZ` | Services are probed live, cached 10 s. |
| `name` | string | The instance name. |
| `services[].name` | string | Display name. |
| `services[].kind` | one of `plex`, `jellyfin`, `seerr`, `maintainerr`, `music-assistant`, `home-assistant`, `apollo` | A client ignores kinds it does not know. |
| `services[].url` | string | Base URL a LAN client can use. Built from the host name the client used to fetch the document, so it is reachable from where the client is. `apollo` is the literal `APOLLO_URL`. |
| `services[].version` | string or null | As reported anonymously by the service; null when it does not tell. |

Only services that answer are listed. Default ports: Plex 32400, Jellyfin
8096, Seerr 5055, Maintainerr 6246, Music Assistant 8095, Home Assistant 8123.
Machine-readable form: `tests/launcher_discovery.schema.json`.

Secrets (Seerr key, Home Assistant token, Music Assistant token, Maintainerr
key) are never discoverable; the launcher takes them from the user.

## Why this and not avahi

mDNS needs the host network. `python-zeroconf` (used by Home Assistant) shares
the multicast port with the host's own avahi-daemon; a second avahi daemon in a
container fights it. The same small program serves the JSON, so the document
and the advert cannot disagree. It is built from `stack/discovery/` (one file,
one pinned dependency).

## Notes

- Seerr is probed on 127.0.0.1 and listed even if it is bound there only. Set
  `SEERR_BIND=0.0.0.0` (the standalone default) for the TV to reach it. Under
  the Nivuus installer it stays on loopback.
- Maintainerr has no authentication; keep it off the internet.
- Home Assistant (profile `home-assistant`) and a host-network Plex/Music
  Assistant all take ports on the host: do not enable `home-assistant` where
  another Home Assistant already listens on 8123.

## Apollo / Sunshine (external)

Apollo runs on a Windows host or VM (it needs its virtual display driver and
a GPU); it is not part of this compose. It is an optional prerequisite for the
launcher's games row. The launcher uses: web UI/API `47990/tcp` (HTTPS,
self-signed), and the GameStream ports `47984/tcp`, `47989/tcp`, `48010/tcp`
(pairing with a PIN, box art). Streaming itself goes through Moonlight. To list
it in the discovery JSON, set `APOLLO_URL=https://<apollo-host>:47990` in `.env`.
