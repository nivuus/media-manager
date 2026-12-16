#!/usr/bin/env python3
"""Phase activate du package media-manager : demarrer et cabler la pile.

Trois choses, dans cet ordre, parce que chacune depend de la precedente.

Before any of that: DOCKER ITSELF IS CHECKED. Docker Engine with the compose
v2 plugin is a prerequisite this package requires but does not provision
itself, so ensure_docker() runs `docker compose version` first and fails
with an English message naming what is missing — instead of leaving the
first real compose call to fail cryptically, or crash outright if the
docker command does not exist at all.

1. DEMARRER LA PILE — mais SEULEMENT les services qui n'ont aucun conteneur.
   C'est ici, et pas en phase install, parce qu'il faut le reseau : quatorze
   images doivent etre tirees.

   UN `docker compose up -d` GLOBAL EST FAUX ICI, et l'erreur a ete commise :
   il redemarre aussi les conteneurs ARRETES, or les deux nodes Tdarr sont
   deliberement stoppes par les hooks libvirt du package console pendant une
   partie — le node CPU pour rendre les coeurs a la VM, le node NVENC parce
   qu'un conteneur tenant la carte empeche le bind vfio. Les relancer au
   milieu d'une partie est exactement ce que ces hooks existent pour eviter.
   Un service qui a deja un conteneur a donc un proprietaire ; cette phase ne
   le touche pas.

   A compose failure is never swallowed either. `config`, `ps -a` and `up`
   all raise ActivationError on a non-zero exit (see compose_services()
   below) instead of quietly reading as "nothing to create" — a failing
   `config` used to report the phase done regardless — or "no container
   exists" — a failing `ps -a` used to make every declared service,
   including ones the console package's hooks stopped on purpose, look new
   and get sent through `up -d` again. A failing `up` itself is fatal too,
   even a partial one (e.g. tdarr-node-nvenc alone failing while the console
   VM holds the GPU): this phase exits non-zero so the engine retries it,
   rather than silently declaring the media library installed while one
   requested service never started.

2. HARVEST THE API KEYS. They do not exist yet at wizard time — each service
   generates its own on first start, inside its config volume's config.xml.
   Without this harvest, reset-error and update-wanted (the two timers this
   phase arms) would run
   indefinitely against an empty key: armed, announced, and silently inert.
   Only Radarr, Sonarr and Prowlarr can be harvested this way; Bazarr,
   Tautulli and Seerr keep theirs elsewhere and stay to be filled in by
   hand.

2b. THE SETTINGS RECYCLARR CANNOT REACH, in Radarr and Sonarr
   (configure_arr_settings): the recycle bin (hooks/recycle_bin.py), its
   directories under MEDIA_ROOT then the setting, only while it is empty;
   the default delay profile (hooks/delay_profile.py), which lets a French
   release skip the torrent delay; and every indexer's failDownloads
   (hooks/fail_downloads.py), which fails a download holding an executable. Here and not in install: the media
   disk is a runtime path, outside the --root install writes under, and the
   settings need the services up.

2c. RESTART RECYCLARR WHEN ITS CONFIGURATION CHANGED (hooks/recyclarr_reload.py).
   Recyclarr 9 syncs with the configuration its server loaded, so a new
   recyclarr.yml laid by an update was ignored until a manual restart. Only a
   running container is restarted, and only when the shipped files differ from
   the ones it was last restarted with.

3. ARMER LES TIMERS. Par SYMLINK, jamais par `systemctl enable` : systemctl
   echoue silencieusement en environnement contraint — une sous-commande de
   consultation n'affiche simplement rien — donc un enable qui « a rendu » ne
   dit rien. Un lien existe ou leve. Neuf entrees de sockets.target.wants sur
   l'hote de reference sont des fichiers ORDINAIRES, que systemd ignore avec
   « is not a symlink, ignoring » : chaque lien pose ici est verifie.

Les liens seuls ne rendent correct que le PROCHAIN demarrage. L'unite qui
execute cette phase est WantedBy=multi-user.target, donc elle tourne APRES que
timers.target a ete atteint : sans un daemon-reload et un start explicite, les
timers ne tiquent qu'au deuxieme redemarrage alors que le fichier d'etat dit
que le package est active. Ils sont donc demarres ici aussi, en tolerant
l'echec, puisque les liens garantissent le boot suivant de toute facon.
"""
import argparse
import functools
import json
import os
import subprocess
import sys
import time
import xml.etree.ElementTree as ET

import arr_config
import delay_profile
import fail_downloads
import lingarr_setup
import recycle_bin
import recyclarr_reload
from atomic_env import write_env
from install import env_identity

DEPLOY = "/opt/nivuus/media-manager"
UNIT_DIR = "etc/systemd/system"

DOCKER_REQUIRED_MSG = ("Docker Engine with the compose v2 plugin is required "
                       "(enable the installer's docker feature)")

# Disk cleanup is not a timer any more: Maintainerr runs it (see
# stack/docker-compose.yml), and install.py retires the old cleanup units.
TIMERS = [
    "media-manager-reset-error.timer",
    "media-manager-update-wanted.timer",
]

# Variable du .env -> config.xml qui porte la cle, relatif au deploiement.
HARVEST = {
    "RADARR_API_KEY": "radarr/config.xml",
    "SONARR_API_KEY": "sonarr/config.xml",
    "PROWLARR_API_KEY": "prowlarr/config.xml",
}

# Services that read the Radarr/Sonarr API keys from their environment, once,
# when their container is created. Created in the same wave as everything
# else, on a fresh install they would start with the empty keys of the .env
# and keep them until recreated by hand: they are created after the harvest.
KEY_CONSUMERS = ("recyclarr", "lingarr")

# Optional (profile `lingarr`): configured through its API when declared.
LINGARR = "lingarr"

# Un service qui tire son image puis initialise sa base met des minutes, pas
# des secondes. Borne large, mais bornee : la phase dispose de 7200 s au total.
HARVEST_TIMEOUT = 600
HARVEST_INTERVAL = 10


def emit(event):
    print(json.dumps(event), flush=True)


def harvest_key(path):
    """La valeur de <ApiKey> dans un config.xml d'*arr, "" si indisponible.

    Ne leve jamais : un fichier absent signifie « le service n'a pas fini de
    demarrer », et un XML tronque « il ecrivait pendant qu'on lisait ». Les
    deux sont des etats transitoires que l'appelant doit reessayer, pas des
    erreurs qui doivent faire echouer l'activation.
    """
    try:
        root = ET.parse(path).getroot()
    except (OSError, ET.ParseError):
        return ""
    node = root.find("ApiKey")
    return (node.text or "").strip() if node is not None else ""


def fill_env(text, keys):
    """Le .env, avec les seules valeurs VIDES renseignees.

    Une valeur deja presente n'est jamais ecrasee : en production le .env
    porte les cles reelles, et les remplacer par ce qu'un conteneur
    fraichement demarre a genere casserait les trois scripts de maintenance.
    Une recolte infructueuse ("") ne touche rien non plus.
    """
    lines = []
    for line in text.splitlines():
        stripped = line.strip()
        if stripped and not stripped.startswith("#") and "=" in stripped:
            key, _, value = stripped.partition("=")
            key = key.strip()
            if key in keys and keys[key] and not value.strip():
                lines.append(f"{key}={keys[key]}")
                continue
        lines.append(line)
    return "\n".join(lines) + ("\n" if text.endswith("\n") else "")


def arm(root, unit, wants):
    """Lier une unite dans son repertoire .wants. Idempotent.

    Returns False, arming nothing, when the unit is a symlink: an operator's
    mask, which install.py leaves in place and this phase respects. Raises
    FileNotFoundError when the unit is missing — a dangling link is worse
    than none, because it reads as armed.
    """
    unit_path = os.path.join(root, UNIT_DIR, unit)
    if os.path.islink(unit_path):
        return False
    if not os.path.isfile(unit_path):
        raise FileNotFoundError(unit_path)

    wants_dir = os.path.join(root, UNIT_DIR, wants)
    os.makedirs(wants_dir, exist_ok=True)
    link = os.path.join(wants_dir, unit)

    target = f"/{UNIT_DIR}/{unit}"
    if os.path.islink(link) and os.readlink(link) == target:
        return True
    if os.path.lexists(link):
        os.remove(link)      # un fichier ordinaire ici est le bug, pas un etat
    os.symlink(target, link)
    return True


class ActivationError(RuntimeError):
    """A prerequisite or a docker compose call failed.

    The phase must stop right there and report non-zero, so the engine can
    retry it, instead of continuing on a view of the stack it cannot trust.
    """


def ensure_docker():
    """Verify Docker Engine with the compose v2 plugin, before any compose call.

    This package requires it but does not provision it itself — how it gets
    onto the host (the installer's docker feature, a pre-provisioned image,
    ...) is outside this hook's concern. Without this check, a missing or
    incomplete install would only surface as docker compose's own cryptic
    failure, or an uncaught crash if the docker command does not exist at
    all.
    """
    try:
        proc = subprocess.run(["docker", "compose", "version"],
                              capture_output=True, text=True)
    except OSError as error:
        raise ActivationError(f"{DOCKER_REQUIRED_MSG}: {error}") from error
    if proc.returncode != 0:
        detail = (proc.stderr or proc.stdout or "").strip()
        raise ActivationError(f"{DOCKER_REQUIRED_MSG}: {detail}")


def compose(*args):
    """Docker Compose dans le repertoire de deploiement."""
    return subprocess.run(["docker", "compose", *args], cwd=DEPLOY,
                          capture_output=True, text=True)


def compose_services(*args):
    """The service names one compose subcommand prints, one per line.

    Raises ActivationError on a non-zero exit instead of returning []: a
    failing `docker compose config` must not read as "nothing to create"
    (silent success), and a failing `docker compose ps` must not read as "no
    container exists" — which would send every service compose already
    knows about, including ones the console package's libvirt hooks
    deliberately stopped, through `up -d` again.
    """
    proc = compose(*args)
    if proc.returncode != 0:
        detail = (proc.stderr or "").strip()
        raise ActivationError(f"docker compose {' '.join(args)}: {detail}")
    return [name for name in (proc.stdout or "").split() if name]


def services_to_start(declared, existing):
    """Les services declares qui n'ont encore AUCUN conteneur.

    Un service qui a deja un conteneur — meme arrete — a un proprietaire, et
    ce n'est pas cette phase. Voir la regle 1 du docstring du module : les
    hooks libvirt du package console arretent les deux nodes Tdarr pendant
    une partie, et un `up -d` global les ressusciterait au milieu du jeu.

    L'ordre de `declared` est conserve : compose respecte les depends_on de
    toute facon, mais une liste stable rend la trace de progression lisible.
    """
    have = set(existing)
    return [name for name in declared if name not in have]


def compose_up(services):
    """`docker compose up -d` on exactly these services, raising on failure."""
    proc = compose("up", "-d", *services)
    if proc.returncode != 0:
        detail = (proc.stderr or "").strip()
        raise ActivationError(
            f"docker compose up -d {' '.join(services)}: {detail}")


def start_units(units):
    """Recharger systemd et demarrer les unites. Ne leve jamais.

    systemctl est legitimement inutilisable en environnement contraint, et
    chaque unite est deja liee — le prochain demarrage est correct avec ou
    sans ceci.
    """
    failed = []
    subprocess.run(["systemctl", "daemon-reload"], capture_output=True)
    for unit in units:
        proc = subprocess.run(["systemctl", "start", unit],
                              capture_output=True, text=True)
        if proc.returncode != 0:
            failed.append(unit)
    return failed


def configure_arr_settings(env_text):
    """Radarr's and Sonarr's recycle bin, default delay profile and failDownloads.

    Keys come from the effective .env, not from this run's harvest: a key
    already in the .env is never harvested again (see fill_env).
    """
    uid, gid = env_identity(env_text)
    recycle_bin.ensure_dirs(recycle_bin.media_root(env_text), uid, gid)
    keys = {variable: recycle_bin.env_value(env_text, variable)
            for _, variable in arr_config.APPS.values()}
    for msg in (recycle_bin.configure(keys) + delay_profile.configure(keys)
                + fail_downloads.configure(keys)):
        emit({"event": "progress", "pct": 82, "msg": msg})


def run_phase(root):
    """The activate phase's body: start the stack, harvest keys, arm timers.

    Separated from main() so it can be called directly, with a fake
    subprocess.run, from tests/test_activate_hook.py — the docker
    prerequisite and compose failure paths (items 3-4) are exercised this
    way, without a real Docker.
    """
    try:
        ensure_docker()
        emit({"event": "progress", "pct": 10, "msg": "Demarrage de la mediatheque"})
        declared = compose_services("config", "--services")
        todo = services_to_start(declared,
                                 compose_services("ps", "-a", "--services"))
        # Key consumers wait for the harvest below (see KEY_CONSUMERS).
        later = [name for name in todo if name in KEY_CONSUMERS]
        first = [name for name in todo if name not in KEY_CONSUMERS]
        if first:
            compose_up(first)
        elif not later:
            emit({"event": "progress", "pct": 40,
                  "msg": "Tous les services ont deja un conteneur, rien a creer"})
    except ActivationError as exc:
        print(f"media-manager activate: {exc}", file=sys.stderr)
        return 1

    emit({"event": "progress", "pct": 50, "msg": "Recolte des cles API"})
    deadline = time.time() + HARVEST_TIMEOUT
    keys = {}
    while time.time() < deadline:
        keys = {var: harvest_key(os.path.join(DEPLOY, rel))
                for var, rel in HARVEST.items()}
        if all(keys.values()):
            break
        time.sleep(HARVEST_INTERVAL)

    missing = sorted(var for var, value in keys.items() if not value)
    if missing:
        # Pas un echec : la pile tourne, et une cle manquante se renseigne a la
        # main. Mais jamais silencieux — les timers concernes ne feront rien.
        emit({"event": "progress", "pct": 70,
              "msg": "Cles non recoltees, a renseigner a la main : "
                     + ", ".join(missing)})

    env_path = os.path.join(DEPLOY, ".env")
    with open(env_path) as fh:
        filled = fill_env(fh.read(), keys)
    # Atomic: a harvest that changes nothing (every key already set) must
    # not touch the file at all, and mode 0600 is guaranteed by write_env.
    write_env(env_path, filled)

    try:
        if later:
            emit({"event": "progress", "pct": 75,
                  "msg": "Demarrage de " + ", ".join(later)})
            compose_up(later)
        running = functools.partial(compose_services, "ps", "--status", "running", "--services")
        for msg in recyclarr_reload.apply(DEPLOY, compose, declared, todo, running):
            emit({"event": "progress", "pct": 78, "msg": msg})
        if LINGARR in declared:
            for msg in lingarr_setup.configure():
                emit({"event": "progress", "pct": 80, "msg": msg})
        configure_arr_settings(filled)
    except (ActivationError, lingarr_setup.LingarrSetupError,
            recyclarr_reload.RecyclarrReloadError,
            arr_config.ArrConfigError, ValueError, OSError) as exc:
        print(f"media-manager activate: {exc}", file=sys.stderr)
        return 1

    emit({"event": "progress", "pct": 85, "msg": "Armement des timers"})
    armed = []
    try:
        for timer in TIMERS:
            if arm(root, timer, "timers.target.wants"):
                armed.append(timer)
            else:
                emit({"event": "progress", "pct": 85,
                      "msg": f"{timer}: masked by the operator (a symlink),"
                             " left alone: neither armed nor started"})
    except FileNotFoundError as exc:
        print(f"media-manager activate: unit to arm is missing: {exc}", file=sys.stderr)
        return 1
    failed = start_units(armed)
    if failed:
        emit({"event": "progress", "pct": 95,
              "msg": "Timers lies mais non demarres, actifs au prochain "
                     "redemarrage : " + ", ".join(failed)})

    emit({"event": "done"})
    return 0


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--phase", required=True)
    parser.add_argument("--root", default="/")
    args = parser.parse_args()
    json.load(sys.stdin)          # le contexte est lu, rien n'en depend ici
    root = args.root.rstrip("/") or "/"
    return run_phase(root)


if __name__ == "__main__":
    sys.exit(main())
