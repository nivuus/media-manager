#!/usr/bin/env python3
"""Make a running Recyclarr server use the configuration the package laid.

Recyclarr 9 is a long-running server, and `recyclarr sync` is only a client
that hands the job to it: the server syncs with the configuration it holds
in memory. An update that lays a new recyclarr.yml therefore changed nothing
until the container was restarted by hand. On 2026-12-16, two syncs ran 1 min
40 s and 2 min after the 1.8.2 update and both reported success with the
previous quality profiles. The documented once-a-minute reload of the YAML
did not happen, and settings.yml (which declares this stack's own custom
formats) needs a restart according to the documentation anyway.

So the activate phase restarts the service when the configuration it ships
differs from the one the running server was last restarted with. The
fingerprint covers exactly what the package ships (CONFIG_PATHS) and never
what the service writes (state/, logs/, resources/). It is stored outside the
service's bind mount (STAMP), so the container cannot forge it.

- A container that is not running is left alone, as activate leaves every
  existing container: whoever stopped it owns it, and it reads the current
  files when it starts. Its stamp is recorded, since it will start with them.
- A container this phase has just created read the current files: the
  stamp is recorded, nothing is restarted.
- A failed restart raises, and the stamp is not written: the next activate
  tries again instead of believing the server is up to date.
"""
import hashlib
import os

SERVICE = "recyclarr"
# Relative to the deployment: what the package ships, nothing the service
# writes itself.
CONFIG_DIR = "recyclarr"
CONFIG_PATHS = ("recyclarr.yml", "settings.yml", "custom-formats")
STAMP = ".recyclarr-config.sha256"


class RecyclarrReloadError(RuntimeError):
    """The restart that applies a new configuration failed."""


def _config_files(config_dir):
    """Every shipped configuration file, as sorted paths relative to config_dir."""
    files = []
    for entry in CONFIG_PATHS:
        path = os.path.join(config_dir, entry)
        if os.path.isdir(path):
            for parent, dirs, names in os.walk(path):
                dirs.sort()
                files += [os.path.relpath(os.path.join(parent, name), config_dir)
                          for name in names]
        elif os.path.isfile(path):
            files.append(entry)
    return sorted(files)


def fingerprint(deploy):
    """SHA-256 over the names and contents of the shipped configuration."""
    config_dir = os.path.join(deploy, CONFIG_DIR)
    digest = hashlib.sha256()
    for rel in _config_files(config_dir):
        with open(os.path.join(config_dir, rel), "rb") as fh:
            content = fh.read()
        digest.update(rel.encode() + b"\0")
        digest.update(str(len(content)).encode() + b"\0")
        digest.update(content)
    return digest.hexdigest()


def _read_stamp(deploy):
    try:
        with open(os.path.join(deploy, STAMP)) as fh:
            return fh.read().strip()
    except FileNotFoundError:
        return None


def _write_stamp(deploy, value):
    path = os.path.join(deploy, STAMP)
    tmp = path + ".tmp"
    with open(tmp, "w") as fh:
        fh.write(value + "\n")
    os.replace(tmp, path)


def apply(deploy, compose, declared, created, running):
    """Restart Recyclarr if its shipped configuration changed. Returns messages.

    compose(*args) runs docker compose in the deployment and returns the
    CompletedProcess. declared and created are service names: those compose
    knows, and those this phase has just created. running() returns the
    services running now; it is only called when the configuration changed.
    """
    if SERVICE not in declared:
        return []
    current = fingerprint(deploy)
    if _read_stamp(deploy) == current:
        return []
    if SERVICE not in created and SERVICE in running():
        proc = compose("restart", SERVICE)
        if proc.returncode != 0:
            detail = (proc.stderr or "").strip()
            raise RecyclarrReloadError(f"docker compose restart {SERVICE}: {detail}")
        _write_stamp(deploy, current)
        return ["Recyclarr restarted: new configuration, applied at its next sync"]
    _write_stamp(deploy, current)
    return []
