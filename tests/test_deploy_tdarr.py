#!/usr/bin/env python3
"""deploy_tdarr.py pushes the Local plugins to the nodes before the flow.

A flow naming a plugin the nodes lack fails every job it reaches, and a
restart of Tdarr 3.10.00 does not rebuild the plugin archive. sync_plugins
must ask the server for a sync when the archive is older than the plugins,
leave it alone otherwise, and fail when the archive is not rebuilt.

Run: python3 tests/test_deploy_tdarr.py
"""
import os
import pathlib
import sys
import tempfile
import time

sys.dont_write_bytecode = True
REPO = pathlib.Path(__file__).resolve().parents[1]
sys.path.insert(0, str(REPO / "stack" / "scripts" / "tdarr"))
import deploy_tdarr  # noqa: E402

failures = []


def check(label, got, want):
    if got != want:
        failures.append(f"{label}: got {got!r}, want {want!r}")


class FakeServer:
    """Records calls; on sync-plugins, rewrites the archive unless told not to."""

    def __init__(self, archive, rebuilds=True):
        self.archive, self.rebuilds, self.calls = archive, rebuilds, []

    def post(self, path, data):
        self.calls.append(path)
        if path == "sync-plugins" and self.rebuilds:
            pathlib.Path(self.archive).write_bytes(b"zip")


def do(label, action):
    action()


def setup(root, archive_age, plugin_age):
    plugins = pathlib.Path(root, "Plugins", "LocalFlowPlugins", "video", "x", "1.0.0")
    plugins.mkdir(parents=True)
    plugin = plugins / "index.js"
    plugin.write_text("//")
    archive = pathlib.Path(root, "nodePlugins.Zip")
    archive.write_bytes(b"old")
    now = time.time()
    os.utime(plugin, (now - plugin_age, now - plugin_age))
    os.utime(archive, (now - archive_age, now - archive_age))
    return str(pathlib.Path(root, "Plugins")), str(archive)


with tempfile.TemporaryDirectory() as root:
    plugins, archive = setup(root, archive_age=86400, plugin_age=60)
    server = FakeServer(archive)
    deploy_tdarr.sync_plugins(server, True, do, plugins=plugins, archive=archive, timeout=2)
    check("stale archive: sync requested", server.calls, ["sync-plugins"])

with tempfile.TemporaryDirectory() as root:
    plugins, archive = setup(root, archive_age=60, plugin_age=86400)
    server = FakeServer(archive)
    deploy_tdarr.sync_plugins(server, True, do, plugins=plugins, archive=archive, timeout=2)
    check("fresh archive: no sync", server.calls, [])

with tempfile.TemporaryDirectory() as root:
    plugins, archive = setup(root, archive_age=86400, plugin_age=60)
    server = FakeServer(archive, rebuilds=False)
    try:
        deploy_tdarr.sync_plugins(server, True, do, plugins=plugins, archive=archive, timeout=1)
        check("archive never rebuilt: fails", "returned", "SystemExit")
    except SystemExit as exc:
        check("failure names the server log", "Error zipping plugins folder" in str(exc), True)

with tempfile.TemporaryDirectory() as root:
    plugins, archive = setup(root, archive_age=86400, plugin_age=60)
    server = FakeServer(archive)
    deploy_tdarr.sync_plugins(server, False, lambda label, action: None,
                              plugins=plugins, archive=archive, timeout=1)
    check("dry run: nothing posted", server.calls, [])

if failures:
    print("\n".join(failures))
    sys.exit(1)
print("test_deploy_tdarr: OK")
