#!/usr/bin/env python3
"""Nivuus discovery: mDNS `_nivuus._tcp` plus /.well-known/nivuus.json.

The JSON lists the services of this stack that answer right now: name, kind,
base URL on the LAN, version. Never a secret, never a token: only what each
service already answers anonymously. The schema is docs/launcher-discovery.md.

The service runs on the host network, so it probes its neighbours on
127.0.0.1, and rewrites each URL with the host name the CLIENT used to reach
this document (the Host header): the TV gets an address it can reach without
this container having to know the LAN address it sits on.
"""
import json
import os
import re
import socket
import sys
import threading
import time
import urllib.error
import urllib.request
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timezone
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

SCHEMA = "nivuus-discovery"
SCHEMA_VERSION = 1
WELL_KNOWN = "/.well-known/nivuus.json"
PROBE_TIMEOUT = 1.0
CACHE_SECONDS = 10


def _json_field(field):
    def parse(body):
        # Case-insensitive: Jellyfin answers "version" while its startup
        # wizard runs and "Version" once it is done.
        try:
            fields = {k.lower(): v for k, v in json.loads(body).items()}
        except (ValueError, AttributeError):
            return None
        value = fields.get(field.lower())
        return value if isinstance(value, str) else None
    return parse


def _plex_version(body):
    match = re.search(r'\bversion="([^"]+)"', body)
    return match.group(1) if match else None


# kind -> (display name, port, probe path or None for a bare TCP connect,
#          version parser). Every probe path answers without credentials.
SERVICES = {
    "plex": ("Plex", 32400, "/identity", _plex_version),
    "jellyfin": ("Jellyfin", 8096, "/System/Info/Public", _json_field("Version")),
    "seerr": ("Seerr", 5055, "/api/v1/status", _json_field("version")),
    "maintainerr": ("Maintainerr", 6246, None, None),
    "music-assistant": ("Music Assistant", 8095, "/info", _json_field("server_version")),
    "home-assistant": ("Home Assistant", 8123, None, None),
}


def probe(kind, host="127.0.0.1", timeout=PROBE_TIMEOUT):
    """(present, version) for one local service. Never raises."""
    _, port, path, parser = SERVICES[kind]
    if path is None:
        try:
            with socket.create_connection((host, port), timeout=timeout):
                return True, None
        except OSError:
            return False, None
    try:
        with urllib.request.urlopen(f"http://{host}:{port}{path}", timeout=timeout) as resp:
            body = resp.read(65536).decode("utf-8", "replace")
    except urllib.error.HTTPError:
        return True, None          # it answered: it is there, just not to us
    except (OSError, ValueError):
        return False, None
    return True, parser(body) if parser else None


def host_only(host_header):
    """The host part of a Host header, IPv6 brackets kept, port dropped."""
    host = (host_header or "").strip()
    if host.startswith("["):
        return host.split("]", 1)[0] + "]" if "]" in host else host
    return host.rsplit(":", 1)[0] if host.count(":") == 1 else host


def build_document(host, probe_fn=None, apollo_url="", now=None, name="Nivuus"):
    """The discovery document for a client that reached us as `host`."""
    probe_fn = probe_fn or probe
    host = host_only(host) or "localhost"
    with ThreadPoolExecutor(max_workers=len(SERVICES)) as pool:
        results = list(pool.map(probe_fn, SERVICES))
    services = []
    for kind, (present, version) in zip(SERVICES, results):
        if present:
            display, port, _, _ = SERVICES[kind]
            services.append({"name": display, "kind": kind,
                             "url": f"http://{host}:{port}", "version": version})
    if apollo_url:
        services.append({"name": "Apollo", "kind": "apollo",
                         "url": apollo_url, "version": None})
    stamp = (now or datetime.now(timezone.utc)).strftime("%Y-%m-%dT%H:%M:%SZ")
    return {"schema": SCHEMA, "schema_version": SCHEMA_VERSION,
            "generated_at": stamp, "name": name, "services": services}


class Handler(BaseHTTPRequestHandler):
    apollo_url = ""
    instance_name = "Nivuus"
    _cache = {}
    _lock = threading.Lock()

    def do_GET(self):
        if self.path.split("?", 1)[0] != WELL_KNOWN:
            self.send_error(404)
            return
        host = self.headers.get("Host", "")
        with self._lock:
            hit = self._cache.get(host)
            if not hit or time.monotonic() - hit[0] > CACHE_SECONDS:
                doc = build_document(host, apollo_url=self.apollo_url,
                                     name=self.instance_name)
                hit = self._cache[host] = (time.monotonic(), doc)
        body = json.dumps(hit[1], indent=2).encode()
        self.send_response(200)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(body)))
        self.send_header("Cache-Control", "no-store")
        self.end_headers()
        self.wfile.write(body)

    def log_message(self, fmt, *args):
        pass


def advertise(name, port):
    """Publish _nivuus._tcp. Returns a callable that withdraws it."""
    import ifaddr
    from zeroconf import IPVersion, ServiceInfo, Zeroconf

    hostname = socket.gethostname()
    addresses = [ip.ip for adapter in ifaddr.get_adapters() for ip in adapter.ips
                 if ip.is_IPv4 and not ip.ip.startswith("127.")]
    zc = Zeroconf(ip_version=IPVersion.V4Only)
    info = ServiceInfo(
        "_nivuus._tcp.local.", f"{name}._nivuus._tcp.local.", port=port,
        properties={"v": "1", "path": WELL_KNOWN},
        parsed_addresses=addresses,
        server=f"{hostname}.local.")
    zc.register_service(info)
    return lambda: (zc.unregister_service(info), zc.close())


def main():
    port = int(os.environ.get("DISCOVERY_PORT") or 8098)
    name = os.environ.get("DISCOVERY_NAME") or "Nivuus"
    Handler.apollo_url = os.environ.get("APOLLO_URL", "").strip()
    Handler.instance_name = name
    server = ThreadingHTTPServer(("0.0.0.0", port), Handler)
    withdraw = advertise(name, port)
    print(f"discovery: {WELL_KNOWN} on :{port}, _nivuus._tcp as {name!r}", flush=True)
    try:
        server.serve_forever()
    finally:
        withdraw()


if __name__ == "__main__":
    sys.exit(main())
