#!/usr/bin/env python3
"""Le hook install, verifie par ses ARTEFACTS sous une racine temporaire.

Jamais par des appels simules : tout l'interet de ce hook est ce qu'il laisse
sur le systeme de fichiers cible, et un test qui simulerait la copie ne
prouverait rien a son sujet.

Les deux cas qui ont motive le plus de code sont ici : un .env existant n'est
JAMAIS ecrase (en production il porte les cles API reelles et les identifiants
Plex), et une reponse booleenne recue sous forme de chaine est refusee, jamais
convertie — bool("false") vaut True en Python, et ce piege a deja ete rencontre
deux fois dans ce projet.

The git-tracked-copy behaviour (checkout vs. export, symlink hardening) lives
in hooks/safe_copy.py and is tested in tests/test_safe_copy.py instead.

Run: python3 tests/test_install_hook.py
"""
import os
import pathlib
import re
import stat
import subprocess
import sys
import tempfile

# Keep the test run from leaving a __pycache__ in tests/.
sys.dont_write_bytecode = True

from hook_fixtures import ANSWERS, context, fake_group_file  # noqa: E402

REPO = pathlib.Path(__file__).resolve().parents[1]
HOOK = REPO / "hooks" / "install.py"
DEST_REL = "opt/nivuus/media-manager"

failures = []


def check(label, got, want):
    if got != want:
        failures.append(f"{label}: got {got!r}, want {want!r}")


def run(root, answers):
    return subprocess.run(
        [sys.executable, str(HOOK), "--phase", "install", "--root", root],
        input=context(answers), capture_output=True, text=True, cwd=str(REPO))


def env_values(path):
    values = {}
    for line in pathlib.Path(path).read_text().splitlines():
        line = line.strip()
        if line and not line.startswith("#") and "=" in line:
            key, _, value = line.partition("=")
            values[key.strip()] = value.strip()
    return values


# --- Installation nominale ------------------------------------------------
with tempfile.TemporaryDirectory() as root:
    fake_group_file(root)
    proc = run(root, ANSWERS)
    check("code de sortie", proc.returncode, 0)

    dest = pathlib.Path(root) / DEST_REL

    # La pile entiere a ete deposee, y compris les assets Tdarr.
    for rel in ("docker-compose.yml", "docker-compose.qsv.yml",
                "reset-error.py", "update_wanted.py",
                "tdarr/flows/OLED4K_norm_v6.json",
                "tdarr/server/Tdarr/Plugins/FlowPlugins/LocalFlowPlugins/audio/"
                "ensureStereoPerLanguage/1.0.0/index.js",
                "scripts/tdarr/build_flow_v6.py",
                "scripts/tdarr/deploy_tdarr.py",
                "scripts/tdarr/requeue_outdated.py"):
        check(f"depose: {rel}", (dest / rel).is_file(), True)

    # reset-error.py and update_wanted.py are thin wrappers: what the units
    # actually run is the maintenance package next to them, so every one of
    # its modules must land there too, byte for byte.
    modules = sorted((REPO / "stack" / "maintenance").glob("*.py"))
    check("maintenance package found in the source",
          {"__init__.py", "reset_error.py", "update_wanted.py"}
          <= {module.name for module in modules}, True)
    for module in modules:
        deployed = dest / "maintenance" / module.name
        check(f"deployed: maintenance/{module.name}",
              deployed.is_file() and deployed.read_bytes() == module.read_bytes(), True)

    # env.template ne doit PAS voyager : il n'a plus d'objet une fois rendu,
    # et un operateur qui le trouve a cote du .env ne sait pas lequel fait foi.
    check("env.template non depose", (dest / "env.template").exists(), False)

    env_path = dest / ".env"
    check(".env ecrit", env_path.is_file(), True)
    # 0600 : le fichier porte plex_claim en clair, et recevra les cles API
    # a la phase activate.
    check(".env en 0600",
          stat.S_IMODE(env_path.stat().st_mode), 0o600)

    values = env_values(env_path)
    check("MEDIA_ROOT", values["MEDIA_ROOT"], "/srv/media")
    check("DOWNLOADS_DIR derive", values["DOWNLOADS_DIR"], "/srv/media/Downloads")
    check("MOVIES_DIR derive", values["MOVIES_DIR"], "/srv/media/Movies")
    check("TV_DIR derive", values["TV_DIR"], "/srv/media/TV Shows")
    check("TRANSCODE_DIR", values["TRANSCODE_DIR"], "/srv/transcode")
    check("TZ", values["TZ"], "Europe/Paris")
    check("PUID", values["PUID"], "1000")
    # Les GID viennent du /etc/group de la CIBLE, pas de l'hote qui installe.
    check("VIDEO_GID lu sur la cible", values["VIDEO_GID"], "44")
    check("RENDER_GID lu sur la cible", values["RENDER_GID"], "106")
    check("profil NVENC seul", values["COMPOSE_PROFILES"], "nvenc")
    check("secret reporte", values["PLEX_CLAIM"], "claim-abc")
    # Les cles API n'existent pas encore : chaque service la genere a son
    # premier demarrage. La phase activate les recoltera.
    check("cle Radarr vide", values["RADARR_API_KEY"], "")
    # Recyclarr's key is the exception: no service generates it, and the v9
    # server refuses to start without at least 32 characters.
    check("Recyclarr key generated",
          re.fullmatch(r"[0-9a-f]{64}", values["RECYCLARR_API_KEY"]) is not None, True)

    # COMPOSE_FILE reflete la presence reelle de /dev/dri sur cette machine.
    expected_files = ("docker-compose.yml:docker-compose.qsv.yml"
                      if os.path.isdir("/dev/dri") else "docker-compose.yml")
    check("COMPOSE_FILE", values["COMPOSE_FILE"], expected_files)

    # Les quatre unites sont posees, en 0644 : une unite est une donnee, pas
    # un programme.
    units = pathlib.Path(root) / "etc/systemd/system"
    for job in ("reset-error", "update-wanted"):
        for kind in ("service", "timer"):
            unit = units / f"media-manager-{job}.{kind}"
            check(f"unite posee: {unit.name}", unit.is_file(), True)
            check(f"{unit.name} en 0644",
                  stat.S_IMODE(unit.stat().st_mode), 0o644)
    # Posees, deliberement PAS armees : c'est la phase activate qui arme, une
    # fois qu'il y a une pile a maintenir.
    check("aucun timer arme a l'install",
          (units / "timers.target.wants").exists(), False)

# --- COMPOSE_PROFILES reflete les deux reponses optionnelles --------------
# docker compose lit une liste separee par des virgules ; une chaine vide
# n'active aucun profil, donc ni le node NVENC ni SABnzbd ne demarrent.
for nvenc, usenet, expected in (
        (True, True, "nvenc,usenet"),
        (False, True, "usenet"),
        (False, False, ""),
):
    with tempfile.TemporaryDirectory() as root:
        fake_group_file(root)
        proc = run(root, dict(ANSWERS, nvenc_node=nvenc, usenet=usenet))
        check(f"profils (nvenc={nvenc}, usenet={usenet}): code", proc.returncode, 0)
        values = env_values(pathlib.Path(root) / DEST_REL / ".env")
        check(f"profils (nvenc={nvenc}, usenet={usenet})",
              values["COMPOSE_PROFILES"], expected)

# --- Le .env existant n'est jamais ecrase ---------------------------------
with tempfile.TemporaryDirectory() as root:
    fake_group_file(root)
    dest = pathlib.Path(root) / DEST_REL
    dest.mkdir(parents=True)
    (dest / ".env").write_text(
        "# fichier de production\n"
        "MEDIA_ROOT=/media/data\n"
        "RADARR_API_KEY=cle-reelle-a-conserver\n")

    proc = run(root, ANSWERS)
    check("code de sortie (fusion)", proc.returncode, 0)

    values = env_values(dest / ".env")
    check("valeur existante preservee", values["MEDIA_ROOT"], "/media/data")
    check("cle API preservee", values["RADARR_API_KEY"], "cle-reelle-a-conserver")
    # Les variables nouvelles sont ajoutees, sinon le compose ne demarrerait
    # pas apres la bascule.
    check("VIDEO_GID ajoute", values["VIDEO_GID"], "44")
    check("RENDER_GID ajoute", values["RENDER_GID"], "106")
    check("COMPOSE_PROFILES ajoute", values["COMPOSE_PROFILES"], "nvenc")
    check("commentaire preserve",
          "# fichier de production" in (dest / ".env").read_text(), True)
    # An install that predates Recyclarr v9 gets a key, exactly once.
    first_key = values["RECYCLARR_API_KEY"]
    check("Recyclarr key added to an existing .env",
          re.fullmatch(r"[0-9a-f]{64}", first_key) is not None, True)
    proc = run(root, ANSWERS)
    check("Recyclarr key kept by a reinstall",
          env_values(dest / ".env")["RECYCLARR_API_KEY"], first_key)

# --- An emptied Recyclarr key is generated again ---------------------------
with tempfile.TemporaryDirectory() as root:
    fake_group_file(root)
    dest = pathlib.Path(root) / DEST_REL
    dest.mkdir(parents=True)
    (dest / ".env").write_text("MEDIA_ROOT=/media/data\nRECYCLARR_API_KEY=\n")
    proc = run(root, ANSWERS)
    check("empty Recyclarr key: exit status", proc.returncode, 0)
    check("empty Recyclarr key filled",
          re.fullmatch(r"[0-9a-f]{64}",
                       env_values(dest / ".env")["RECYCLARR_API_KEY"]) is not None, True)

# --- A reinstall with unchanged effective content touches nothing ---------
# write_env() (hooks/atomic_env.py) must skip the write entirely when the
# rendered content already matches: same inode, same mtime. Running install
# twice with identical answers is the case that exercises it end to end.
with tempfile.TemporaryDirectory() as root:
    fake_group_file(root)
    proc = run(root, ANSWERS)
    check("reinstall setup: exit status", proc.returncode, 0)
    env_path = pathlib.Path(root) / DEST_REL / ".env"
    before = env_path.stat()

    proc = run(root, ANSWERS)
    check("reinstall: exit status", proc.returncode, 0)
    after = env_path.stat()
    check("reinstall: same inode (file untouched)", after.st_ino, before.st_ino)
    check("reinstall: same mtime (file untouched)",
          after.st_mtime_ns, before.st_mtime_ns)
    check("reinstall: no leftover temp file",
          sorted(p.name for p in (pathlib.Path(root) / DEST_REL).glob(".env*")),
          [".env"])

# --- Une reponse booleenne mal typee est refusee, pas convertie -----------
with tempfile.TemporaryDirectory() as root:
    fake_group_file(root)
    bad = dict(ANSWERS, nvenc_node="false")
    proc = run(root, bad)
    check("code de sortie (booleen invalide)", proc.returncode, 1)
    check("la cause est nommee", "nvenc_node" in proc.stderr, True)
    # Rien n'a ete ecrit : l'echec arrive avant le premier octet depose.
    check("aucun artefact laisse",
          (pathlib.Path(root) / DEST_REL).exists(), False)

# --- A target whose groups cannot be resolved fails loudly ----------------
# A guessed GID would silently grant the wrong group (or none) access to the
# render nodes: the install must stop, name the group and the file, and leave
# nothing behind.
def check_group_failure(label, group_text, want_in_stderr):
    with tempfile.TemporaryDirectory() as root:
        if group_text is not None:
            path = pathlib.Path(root) / "etc" / "group"
            path.parent.mkdir(parents=True)
            path.write_text(group_text)
        proc = run(root, ANSWERS)
        check(f"{label}: exit code", proc.returncode, 1)
        check(f"{label}: cause named", want_in_stderr in proc.stderr, True)
        check(f"{label}: nothing deployed",
              (pathlib.Path(root) / DEST_REL).exists(), False)


check_group_failure("no /etc/group", None, "etc/group")
check_group_failure("group absent from the file",
                    "root:x:0:\nvideo:x:44:\n", "'render'")
check_group_failure("malformed GID",
                    "root:x:0:\nvideo:x:44:\nrender:x:abc:\n", "'render'")

# --- OnFailure= drop-in: only when the host has systemd-failure-notify@ ----
# The deployed media-manager-*.service units carried a hand-added
# OnFailure=systemd-failure-notify@%n.service line on the reference host,
# added by hand because a reinstall drops it. systemd-failure-notify@.service
# belongs to the host, not to this package, so the drop-in must only
# reference it when it actually exists there.
FAILURE_NOTIFY_UNIT = "systemd-failure-notify@.service"
DROPIN_NAME = "10-on-failure.conf"
DROPIN_CONTENT = "[Unit]\nOnFailure=systemd-failure-notify@%n.service\n"
MAINTENANCE_SERVICES = (
    "media-manager-reset-error.service",
    "media-manager-update-wanted.service",
)


def dropin_path(root, unit):
    return pathlib.Path(root) / "etc/systemd/system" / f"{unit}.d" / DROPIN_NAME


def fake_failure_notify(root):
    path = pathlib.Path(root) / "etc/systemd/system" / FAILURE_NOTIFY_UNIT
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text("[Unit]\nDescription=host-provided\n")


with tempfile.TemporaryDirectory() as root:
    fake_group_file(root)
    fake_failure_notify(root)
    proc = run(root, ANSWERS)
    check("failure-notify present: exit status", proc.returncode, 0)
    for unit in MAINTENANCE_SERVICES:
        path = dropin_path(root, unit)
        check(f"failure-notify present: drop-in written for {unit}",
              path.is_file(), True)
        check(f"failure-notify present: drop-in content for {unit}",
              path.read_text(), DROPIN_CONTENT)
    # Only the .service units get a drop-in, never the .timer units.
    for unit in ("media-manager-reset-error.timer",
                "media-manager-update-wanted.timer"):
        check(f"failure-notify present: no drop-in for {unit}",
              dropin_path(root, unit).exists(), False)

# --- No systemd-failure-notify@ on the host: no drop-in at all -------------
with tempfile.TemporaryDirectory() as root:
    fake_group_file(root)
    proc = run(root, ANSWERS)
    check("failure-notify absent: exit status", proc.returncode, 0)
    for unit in MAINTENANCE_SERVICES:
        check(f"failure-notify absent: no drop-in for {unit}",
              dropin_path(root, unit).exists(), False)

# --- A previous install's drop-in is removed once the host unit is gone ---
# "and nothing else": a sibling drop-in an operator added by hand in the same
# directory must survive.
with tempfile.TemporaryDirectory() as root:
    fake_group_file(root)
    stale = dropin_path(root, "media-manager-reset-error.service")
    stale.parent.mkdir(parents=True)
    stale.write_text(DROPIN_CONTENT)
    sibling = stale.parent / "20-operator-added.conf"
    sibling.write_text("# kept\n")

    proc = run(root, ANSWERS)
    check("failure-notify removed: exit status", proc.returncode, 0)
    check("failure-notify removed: stale drop-in gone", stale.exists(), False)
    check("failure-notify removed: sibling file untouched",
          sibling.read_text(), "# kept\n")

# --- Drop-in removal checks provenance: only OUR exact file is ever touched
# A scratch run found this: any file at 10-on-failure.conf was deleted, so an
# operator's own drop-in for a DIFFERENT notifier was destroyed, and a
# directory at that path crashed the hook outright. The fix only removes a
# regular file (never a symlink) whose content matches exactly.
with tempfile.TemporaryDirectory() as root:
    fake_group_file(root)
    other = dropin_path(root, "media-manager-reset-error.service")
    other.parent.mkdir(parents=True)
    other.write_text("[Unit]\nOnFailure=some-other-notifier@%n.service\n")

    proc = run(root, ANSWERS)
    check("other content: exit status", proc.returncode, 0)
    check("other content: survives", other.read_text(),
          "[Unit]\nOnFailure=some-other-notifier@%n.service\n")

with tempfile.TemporaryDirectory() as root:
    fake_group_file(root)
    linked = dropin_path(root, "media-manager-update-wanted.service")
    linked.parent.mkdir(parents=True)
    real_target = linked.parent / "real-target.conf"
    real_target.write_text(DROPIN_CONTENT)  # matches exactly, through the link
    linked.symlink_to(real_target)

    proc = run(root, ANSWERS)
    check("symlink: exit status", proc.returncode, 0)
    check("symlink: survives as a symlink", linked.is_symlink(), True)
    check("symlink: target untouched", real_target.read_text(), DROPIN_CONTENT)

with tempfile.TemporaryDirectory() as root:
    fake_group_file(root)
    as_dir = dropin_path(root, "media-manager-update-wanted.service")
    as_dir.mkdir(parents=True)
    (as_dir / "nested.txt").write_text("unexpected layout\n")

    proc = run(root, ANSWERS)
    check("directory in the way: exit status (no crash)", proc.returncode, 0)
    check("directory in the way: survives", as_dir.is_dir(), True)
    check("directory in the way: contents untouched",
          (as_dir / "nested.txt").read_text(), "unexpected layout\n")

# --- Drop-in provenance compares bytes, not decoded text (fix round 2, item D)
# _is_our_dropin used to open() in text mode: a non-UTF-8 byte anywhere in the
# file raised UnicodeDecodeError (uncaught -- sync_failure_dropins runs after
# the hook's own try/except block, past the .env and the units already
# written), and universal newlines silently turned a CRLF copy of our content
# into a match, deleting an operator's file that was never byte-identical.
with tempfile.TemporaryDirectory() as root:
    fake_group_file(root)
    other = dropin_path(root, "media-manager-reset-error.service")
    other.parent.mkdir(parents=True)
    latin1_content = "# commentaire, été généré ailleurs\n".encode("latin-1")
    other.write_bytes(latin1_content)

    proc = run(root, ANSWERS)
    check("non-UTF-8 dropin: exit status (no crash)", proc.returncode, 0)
    check("non-UTF-8 dropin: no traceback",
          "UnicodeDecodeError" in proc.stderr, False)
    check("non-UTF-8 dropin: content survives",
          other.read_bytes(), latin1_content)

with tempfile.TemporaryDirectory() as root:
    fake_group_file(root)
    crlf = dropin_path(root, "media-manager-update-wanted.service")
    crlf.parent.mkdir(parents=True)
    crlf_content = DROPIN_CONTENT.replace("\n", "\r\n").encode()
    crlf.write_bytes(crlf_content)

    proc = run(root, ANSWERS)
    check("CRLF dropin: exit status", proc.returncode, 0)
    check("CRLF dropin: survives (not byte-identical to ours)",
          crlf.exists(), True)
    check("CRLF dropin: bytes unchanged", crlf.read_bytes(), crlf_content)

# --- A failure after the copy gets the same clean, named error ------------
# write_env, place_unit and sync_failure_dropins run after copy_stack; an
# OSError there must not escape as a traceback. A regular file where the
# unit directory belongs makes place_unit's makedirs fail.
with tempfile.TemporaryDirectory() as root:
    fake_group_file(root)
    blocker = pathlib.Path(root) / "etc" / "systemd"
    blocker.parent.mkdir(parents=True, exist_ok=True)
    blocker.write_text("not a directory\n")

    proc = run(root, ANSWERS)
    check("unit dir blocked: exit status", proc.returncode, 1)
    check("unit dir blocked: named error",
          proc.stderr.startswith("media-manager install: "), True)
    check("unit dir blocked: no traceback",
          "Traceback" in proc.stderr, False)

if failures:
    print("\n".join(failures))
    sys.exit(1)
print("test_install_hook: OK")
