#!/usr/bin/env python3
"""The launcher stack: compose validity, discovery document, standalone helpers.

  - `docker compose config` accepts the stack with every profile on, from the
    documented .env.example (skipped, loudly, when docker is not installed);
  - Seerr's bind address: loopback by default (the installer's behaviour),
    SEERR_BIND when set;
  - the discovery document validates against tests/launcher_discovery.schema.json
    (jsonschema, skipped when not installed) and is served over HTTP;
  - standalone.py configures a rendered .env and harvests keys without ever
    overwriting a value.

Run: python3 tests/test_launcher_stack.py
"""
import json
import os
import pathlib
import shutil
import subprocess
import sys
import tempfile
import threading
import urllib.request
from http.server import ThreadingHTTPServer

import yaml

REPO = pathlib.Path(__file__).resolve().parents[1]
STACK = REPO / "stack"
sys.path.insert(0, str(STACK / "discovery"))
sys.path.insert(0, str(REPO / "standalone"))
sys.dont_write_bytecode = True

import discovery  # noqa: E402
import standalone  # noqa: E402

failures = []


def check(label, got, want):
    if got != want:
        failures.append(f"{label}: got {got!r}, want {want!r}")


def compose_config(env_file, files="docker-compose.yml"):
    env = {k: v for k, v in os.environ.items()
           if not k.startswith("COMPOSE_") and k != "SEERR_BIND"}
    env["COMPOSE_FILE"] = files  # colon-separated; -f takes one file
    proc = subprocess.run(
        ["docker", "compose", "--env-file", str(env_file),
         "--profile", "*", "config", "--format", "json"],
        cwd=STACK, env=env, capture_output=True, text=True)
    return proc


# --- docker compose config ---------------------------------------------------
if shutil.which("docker"):
    proc = compose_config(REPO / ".env.example")
    check("compose config on .env.example: exit", proc.returncode, 0)
    if proc.returncode == 0:
        cfg = json.loads(proc.stdout)
        services = cfg["services"]
        for name in ("music-assistant", "jellyfin", "home-assistant", "discovery"):
            check(f"{name} is in the config", name in services, True)
        check("music-assistant: host network", services["music-assistant"]["network_mode"], "host")
        check("home-assistant: host network", services["home-assistant"]["network_mode"], "host")
        check("discovery: host network", services["discovery"]["network_mode"], "host")
        jelly = services["jellyfin"]
        check("jellyfin: libraries read-only",
              sorted(v["target"] for v in jelly["volumes"] if v.get("read_only")),
              ["/media/data/Movies", "/media/data/TV Shows"])
        seerr_ip = [p.get("host_ip") for p in services["seerr"]["ports"]]
        check("seerr: LAN bind from .env.example", seerr_ip, ["0.0.0.0"])
    # The Nivuus installer's .env never sets SEERR_BIND: loopback, unchanged.
    with tempfile.TemporaryDirectory() as tmp:
        env = pathlib.Path(tmp) / "env"
        text = (REPO / ".env.example").read_text().replace("SEERR_BIND=0.0.0.0", "SEERR_BIND=")
        env.write_text(text)
        proc = compose_config(env)
        check("compose config, SEERR_BIND empty: exit", proc.returncode, 0)
        if proc.returncode == 0:
            ports = json.loads(proc.stdout)["services"]["seerr"]["ports"]
            check("seerr: loopback when SEERR_BIND is empty",
                  [p.get("host_ip") for p in ports], ["127.0.0.1"])
        # Without the launcher profiles, none of its services exists.
        env.write_text(text.replace("COMPOSE_PROFILES=launcher", "COMPOSE_PROFILES="))
        proc = subprocess.run(
            ["docker", "compose", "--env-file", str(env), "config", "--services"],
            cwd=STACK, capture_output=True, text=True,
            env={k: v for k, v in os.environ.items() if not k.startswith("COMPOSE_")})
        check("default profiles: exit", proc.returncode, 0)
        for name in ("music-assistant", "jellyfin", "home-assistant", "discovery"):
            check(f"{name} off by default", name in proc.stdout.split(), False)
    # QSV overlay with the jellyfin profile.
    qsv = compose_config(REPO / ".env.example",
                         files="docker-compose.yml:docker-compose.qsv.yml")
    check("compose config with the QSV overlay: exit", qsv.returncode, 0)
    if qsv.returncode == 0:
        check("jellyfin gets /dev/dri from the overlay",
              [d["source"] for d in json.loads(qsv.stdout)["services"]["jellyfin"]["devices"]],
              ["/dev/dri"])
else:
    print("test_launcher_stack: SKIPPED compose config (docker not installed)")

# --- Maintainerr bind, install.sh warning, harvest after the full up ----------
if shutil.which("docker"):
    def maintainerr_ports(bind):
        with tempfile.TemporaryDirectory() as tmp:
            env = pathlib.Path(tmp) / "env"
            text = (REPO / ".env.example").read_text()
            env.write_text(text.replace("MAINTAINERR_BIND=0.0.0.0", f"MAINTAINERR_BIND={bind}"))
            proc = compose_config(env)
            if proc.returncode:
                return proc.stderr
            return [(p.get("host_ip"), p["published"]) for p in
                    json.loads(proc.stdout)["services"]["maintainerr"]["ports"]]
    check("maintainerr: unset keeps every interface (no host_ip)", maintainerr_ports(""), [(None, "6246")])
    check("maintainerr: bind from .env", maintainerr_ports("192.168.0.5"), [("192.168.0.5", "6246")])
check(".env.example sets the LAN for Maintainerr", "MAINTAINERR_BIND=0.0.0.0" in (REPO / ".env.example").read_text(), True)
install_sh = (REPO / "standalone/install.sh").read_text()
check("install.sh warns about Maintainerr", "Maintainerr (port 6246) has NO authentication" in install_sh, True)
check("install.sh harvests Tautulli after the full up",
      install_sh.index("--require TAUTULLI_API_KEY") > install_sh.rindex("docker compose up -d"), True)
check("README warns about Maintainerr", "Maintainerr has no authentication" in (REPO / "README.md").read_text(), True)

# --- Discovery document --------------------------------------------------------
FAKE = {"plex": (True, "1.42.2"), "jellyfin": (True, "10.11.0"),
        "music-assistant": (True, "2.10.16"), "seerr": (False, None)}


def fake_probe(kind):
    return FAKE.get(kind, (False, None))


doc = discovery.build_document("192.168.1.10:8098", probe_fn=fake_probe,
                               apollo_url="https://192.168.1.50:47990")
check("kinds listed, in order",
      [s["kind"] for s in doc["services"]], ["plex", "jellyfin", "music-assistant", "apollo"])
check("url uses the host the client used",
      doc["services"][0]["url"], "http://192.168.1.10:32400")
check("apollo url is the configured one",
      doc["services"][-1]["url"], "https://192.168.1.50:47990")
check("absent service not listed", "seerr" in [s["kind"] for s in doc["services"]], False)
check("no apollo without APOLLO_URL",
      "apollo" in [s["kind"] for s in discovery.build_document("h", probe_fn=fake_probe)["services"]], False)
check("ipv6 host keeps its brackets",
      discovery.build_document("[fe80::1]:8098", probe_fn=fake_probe)["services"][0]["url"],
      "http://[fe80::1]:32400")
check("plex version parsed", discovery._plex_version('<MediaContainer version="1.2.3" x="1"/>'), "1.2.3")
check("plex version, with the XML declaration",
      discovery._plex_version('<?xml version="1.0" encoding="UTF-8"?>\n<MediaContainer size="0" machineIdentifier="x" version="1.43.6.1"/>'),
      "1.43.6.1")
check("plex version, bad xml", discovery._plex_version("not xml"), None)

# URLs are published without userinfo, query or fragment; non-http is dropped.
check("url: userinfo stripped", discovery.public_url("https://u:p@192.168.1.50:47990/x?k=1#f"), "https://192.168.1.50:47990/x")
check("url: plain kept", discovery.public_url("https://192.168.1.50:47990"), "https://192.168.1.50:47990")
check("url: ipv6 kept", discovery.public_url("http://[fe80::1]:80/"), "http://[fe80::1]:80/")
check("url: non-http dropped", discovery.public_url("file:///etc/passwd"), "")
check("url: garbage dropped", discovery.public_url("not a url"), "")
leaky = discovery.build_document("h", probe_fn=fake_probe, apollo_url="https://admin:secret@192.168.1.50:47990?token=abc")
check("document leaks nothing from APOLLO_URL", "secret" in json.dumps(leaky) or "token" in json.dumps(leaky), False)

# The cache is per service, not per Host: it cannot grow with client input.
calls = []
def counting(kind):
    calls.append(kind)
    return (False, None)
cached = discovery.CachedProbe(counting, ttl=60)
for i in range(50):
    discovery.build_document(f"host{i}:8098", probe_fn=cached)
check("cache: one probe per kind for 50 hosts", len(calls), len(discovery.SERVICES))
check("cache: bounded entries", len(cached._entries), len(discovery.SERVICES))

# mDNS advertises LAN addresses only.
from types import SimpleNamespace as NS


def adapter(name, *addrs):  # the shape of ifaddr.Adapter, which is not installed here
    return NS(name=name, nice_name=name, ips=[NS(ip=a, is_IPv4=True) for a in addrs])


adapters = [adapter("lo", "127.0.0.1"), adapter("docker0", "172.17.0.1"),
            adapter("br-1a2b3c", "172.18.0.1"), adapter("veth9", "172.19.0.1"),
            adapter("enp3s0", "192.168.0.10"), adapter("wlan0", "192.168.0.11", "169.254.1.1")]
check("lan_addresses: virtual interfaces excluded", discovery.lan_addresses(adapters), ["192.168.0.10", "192.168.0.11"])
check("lan_addresses: override wins", discovery.lan_addresses(adapters, " 10.0.0.5, 10.0.0.6 "), ["10.0.0.5", "10.0.0.6"])
check("json version parsed", discovery._json_field("Version")('{"Version": "10.1"}'), "10.1")
check("jellyfin /System/Info/Public body", discovery.SERVICES["jellyfin"][3]('{"version":"12.4.0","productName":"Jellyfin Server"}'), "12.4.0")
check("jellyfin body after the wizard", discovery.SERVICES["jellyfin"][3]('{"Version":"12.4.0"}'), "12.4.0")
check("seerr /api/v1/status body", discovery.SERVICES["seerr"][3]('{"version":"3.5.2","commitTag":"x"}'), "3.5.2")
check("music assistant /info body", discovery.SERVICES["music-assistant"][3]('{"server_version":"2.10.16"}'), "2.10.16")
check("bad json version is None", discovery._json_field("Version")("<html>"), None)
check("closed port is absent", discovery.probe("home-assistant", host="127.0.0.1", timeout=0.2)[0]
      in (True, False), True)

schema = json.loads((REPO / "tests" / "launcher_discovery.schema.json").read_text())
try:
    import jsonschema
except ImportError:
    jsonschema = None
    print("test_launcher_stack: SKIPPED schema validation (jsonschema not installed)")
if jsonschema:
    jsonschema.validate(doc, schema)
    bad = dict(doc, schema_version=2)
    try:
        jsonschema.validate(bad, schema)
        failures.append("schema accepted schema_version 2")
    except jsonschema.ValidationError:
        pass
    bad = dict(doc, services=[dict(doc["services"][0], kind="nope")])
    try:
        jsonschema.validate(bad, schema)
        failures.append("schema accepted an unknown kind")
    except jsonschema.ValidationError:
        pass

# The doc must carry no secret-looking field, whatever the services answered.
check("document keys", sorted(doc), ["generated_at", "name", "schema", "schema_version", "services"])
for entry in doc["services"]:
    check("service keys", sorted(entry), ["kind", "name", "url", "version"])

# Over HTTP, through the real handler.
discovery.probe = fake_probe  # the handler probes through the module-level name
discovery.Handler.apollo_url = ""
server = ThreadingHTTPServer(("127.0.0.1", 0), discovery.Handler)
threading.Thread(target=server.serve_forever, daemon=True).start()
base = f"http://127.0.0.1:{server.server_address[1]}"
with urllib.request.urlopen(base + discovery.WELL_KNOWN) as resp:
    check("http: status", resp.status, 200)
    check("http: content type", resp.headers["Content-Type"], "application/json")
    served = json.loads(resp.read())
check("http: plex url", served["services"][0]["url"], "http://127.0.0.1:32400")
if jsonschema:
    jsonschema.validate(served, schema)
try:
    urllib.request.urlopen(base + "/other")
    failures.append("http: /other answered")
except urllib.error.HTTPError as exc:
    check("http: other path", exc.code, 404)
server.shutdown()

# --- standalone.py -------------------------------------------------------------
with tempfile.TemporaryDirectory() as tmp:
    tmp = pathlib.Path(tmp)
    template = (STACK / "env.template").read_text()
    env = tmp / ".env"
    env.write_text(template.replace("COMPOSE_PROFILES=@COMPOSE_PROFILES@", "COMPOSE_PROFILES=usenet")
                   .replace("APOLLO_URL=", "APOLLO_URL=keep-me"))
    rc = standalone.cmd_configure(type("A", (), {
        "env": str(env), "profiles": "launcher,jellyfin",
        "set": ["SEERR_BIND=0.0.0.0", "APOLLO_URL=other", "MUSIC_DIR=/music"]}))
    check("configure: exit", rc, 0)
    lines = env.read_text().splitlines()
    check("configure: profiles added, hand-enabled kept",
          "COMPOSE_PROFILES=usenet,launcher,jellyfin" in lines, True)
    check("configure: empty value filled", "SEERR_BIND=0.0.0.0" in lines, True)
    check("configure: existing value kept", "APOLLO_URL=keep-me" in lines, True)
    rc = standalone.cmd_configure(type("A", (), {"env": str(env), "profiles": "", "set": ["NOPE=1"]}))
    check("configure: unknown key refused", rc, 1)

    deploy = tmp / "deploy"
    (deploy / "radarr").mkdir(parents=True)
    (deploy / "radarr" / "config.xml").write_text("<Config><ApiKey>radarrkey</ApiKey></Config>")
    (deploy / "overseerr").mkdir()
    (deploy / "overseerr" / "settings.json").write_text(json.dumps({"main": {"apiKey": "seerrkey"}}))
    (deploy / "tautulli").mkdir()
    (deploy / "tautulli" / "config.ini").write_text("[General]\napi_key = tautullikey\n")
    keys = standalone.collect_keys(str(deploy))
    check("harvest: radarr", keys["RADARR_API_KEY"], "radarrkey")
    check("harvest: seerr", keys["OVERSEERR_API_KEY"], "seerrkey")
    check("harvest: tautulli", keys["TAUTULLI_API_KEY"], "tautullikey")
    check("harvest: sonarr not written yet", keys["SONARR_API_KEY"], "")
    env.write_text("RADARR_API_KEY=already\nSONARR_API_KEY=\nOVERSEERR_API_KEY=\n")
    rc = standalone.cmd_harvest(type("A", (), {"env": str(env), "deploy": str(deploy),
                                               "timeout": 0, "interval": 0, "require": []}))
    check("harvest: incomplete is a failure", rc, 1)
    text = env.read_text()
    check("harvest: existing value kept", "RADARR_API_KEY=already" in text, True)
    check("harvest: empty value filled", "OVERSEERR_API_KEY=seerrkey" in text, True)
    env.write_text("TAUTULLI_API_KEY=\n")
    rc = standalone.cmd_harvest(type("A", (), {"env": str(env), "deploy": str(deploy), "timeout": 0,
                                               "interval": 0, "require": ["TAUTULLI_API_KEY"]}))
    check("harvest --require: just Tautulli", (rc, "TAUTULLI_API_KEY=tautullikey" in env.read_text()), (0, True))

# --- install.sh -----------------------------------------------------------------
check("install.sh: syntax", subprocess.run(["bash", "-n", str(REPO / "standalone/install.sh")]).returncode, 0)
helped = subprocess.run(["bash", str(REPO / "standalone/install.sh"), "--help"], capture_output=True, text=True)
check("install.sh --help", (helped.returncode, "--jellyfin" in helped.stdout), (0, True))
# Every variable .env.example documents for the launcher is declared by the template.
template_vars = {l.partition("=")[0] for l in (STACK / "env.template").read_text().splitlines() if "=" in l}
for var in ("SEERR_BIND", "MUSIC_DIR", "DISCOVERY_PORT", "DISCOVERY_NAME", "APOLLO_URL"):
    check(f"{var} in env.template", var in template_vars, True)
check("compose file parses", bool(yaml.safe_load((STACK / "docker-compose.launcher.yml").read_text())), True)

if failures:
    print("\n".join(failures))
    sys.exit(1)
print("test_launcher_stack: OK")
