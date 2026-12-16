#!/usr/bin/env python3
"""Recyclarr is restarted when the configuration the package ships changed.

Recyclarr 9 syncs with the configuration its server loaded: the 1.8.2 update
laid new quality profiles and two syncs right after it changed nothing. These
cases pin hooks/recyclarr_reload.py, then one activate run end to end.

Run: python3 tests/test_recyclarr_reload.py
"""
import importlib.util
import pathlib
import sys
import tempfile

REPO = pathlib.Path(__file__).resolve().parents[1]
sys.path.insert(0, str(REPO / "hooks"))
sys.path.insert(0, str(REPO / "tests"))
sys.dont_write_bytecode = True

import recyclarr_reload  # noqa: E402
import activate_fakes  # noqa: E402
from activate_fakes import CONFIG, CONFIG_XML, PS_A, VERSION, completed  # noqa: E402

failures = []


def check(label, got, want):
    if got != want:
        failures.append(f"{label}: got {got!r}, want {want!r}")


RESTART = ("restart", "recyclarr")
SHIPPED = {
    "recyclarr/recyclarr.yml": "radarr: {}\n",
    "recyclarr/settings.yml": "server: {}\n",
    "recyclarr/custom-formats/radarr/french.json": "{}\n",
}


def lay(deploy, files):
    for rel, content in files.items():
        path = pathlib.Path(deploy) / rel
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(content)


class Compose:
    """A fake compose(*args) recording calls; restart answers `code`."""

    def __init__(self, code=0):
        self.calls, self.code = [], code

    def __call__(self, *args):
        self.calls.append(args)
        return completed(("docker", "compose", *args), returncode=self.code,
                         stderr="boom" if self.code else "")


def running(*names):
    asked = []

    def query():
        asked.append(True)
        return list(names)
    query.asked = asked
    return query


def apply(deploy, compose, created=(), up=("recyclarr",), declared=("recyclarr",)):
    return recyclarr_reload.apply(str(deploy), compose, list(declared),
                                  list(created), running(*up))


def stamp(deploy):
    path = pathlib.Path(deploy) / recyclarr_reload.STAMP
    return path.read_text().strip() if path.exists() else None


with tempfile.TemporaryDirectory() as deploy:
    lay(deploy, SHIPPED)
    first = recyclarr_reload.fingerprint(deploy)

    # Only what the package ships counts: what the service writes does not.
    lay(deploy, {"recyclarr/state/server.db": "x", "recyclarr/logs/server/a.log": "y",
                 "recyclarr/resources/trash-guides/z": "z"})
    check("service-written files ignored", recyclarr_reload.fingerprint(deploy), first)

    compose = Compose()
    messages = apply(deploy, compose)
    check("no stamp, running: restarted", compose.calls, [RESTART])
    check("no stamp, running: said so", len(messages), 1)
    check("no stamp, running: stamp written", stamp(deploy), first)

    compose = Compose()
    query = running("recyclarr")
    recyclarr_reload.apply(deploy, compose, ["recyclarr"], [], query)
    check("unchanged: nothing run", compose.calls, [])
    check("unchanged: running not even asked", query.asked, [])

    # A custom format is shipped configuration too (settings.yml points at it).
    lay(deploy, {"recyclarr/custom-formats/radarr/french.json": '{"a": 1}\n'})
    changed = recyclarr_reload.fingerprint(deploy)
    check("custom format change: new fingerprint", changed != first, True)

    compose = Compose(code=1)
    try:
        apply(deploy, compose)
        failures.append("failed restart: should raise")
    except recyclarr_reload.RecyclarrReloadError as exc:
        check("failed restart: stderr kept", "boom" in str(exc), True)
    check("failed restart: stamp kept old, next run retries", stamp(deploy), first)

    compose = Compose()
    apply(deploy, compose, up=())
    check("stopped container: left alone", compose.calls, [])
    check("stopped container: stamp written", stamp(deploy), changed)

    lay(deploy, {"recyclarr/recyclarr.yml": "radarr: {a: 1}\n"})
    compose = Compose()
    query = running("recyclarr")
    recyclarr_reload.apply(deploy, compose, ["recyclarr"], ["recyclarr"], query)
    check("just created: not restarted", compose.calls, [])
    check("just created: running not asked", query.asked, [])
    check("just created: stamp written", stamp(deploy), recyclarr_reload.fingerprint(deploy))

    lay(deploy, {"recyclarr/recyclarr.yml": "radarr: {a: 2}\n"})
    compose = Compose()
    check("not declared: nothing", apply(deploy, compose, declared=("radarr",)), [])
    check("not declared: no call", compose.calls, [])

# --- End to end: an update with a running Recyclarr restarts it ------------
spec = importlib.util.spec_from_file_location("activate", REPO / "hooks" / "activate.py")
activate = importlib.util.module_from_spec(spec)
spec.loader.exec_module(activate)
run_phase_with = activate_fakes.phase_runner(activate, REPO)

PS_RUNNING = ("docker", "compose", "ps", "--status", "running", "--services")
DOCKER_RESTART = ("docker", "compose", "restart", "recyclarr")
deploy_files = {
    ".env": "RADARR_API_KEY=r\nSONARR_API_KEY=s\nPROWLARR_API_KEY=p\nPUID=1000\nPGID=1000\n",
    "radarr/config.xml": CONFIG_XML.format("r"),
    "sonarr/config.xml": CONFIG_XML.format("s"),
    "prowlarr/config.xml": CONFIG_XML.format("p"),
    **SHIPPED,
}
routes = {
    VERSION: completed(VERSION),
    CONFIG: completed(CONFIG, stdout="radarr\nrecyclarr\n"),
    PS_A: completed(PS_A, stdout="radarr\nrecyclarr\n"),
    PS_RUNNING: completed(PS_RUNNING, stdout="radarr\nrecyclarr\n"),
    DOCKER_RESTART: completed(DOCKER_RESTART),
    **activate_fakes.timer_routes(),
}
calls, left = [], {}
code, err = run_phase_with(
    routes, deploy_files=deploy_files, calls=calls,
    inspect=lambda deploy, root: left.update(stamp=stamp(deploy)))
check("activate: exit status", (code, err), (0, ""))
check("activate: recyclarr restarted once", calls.count(DOCKER_RESTART), 1)
check("activate: stamp written", left["stamp"] is not None, True)

if failures:
    print("\n".join(failures))
    sys.exit(1)
print("test_recyclarr_reload: OK")
