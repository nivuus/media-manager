#!/usr/bin/env python3
"""Helpers of install.sh, for an install without the Nivuus installer.

  configure  complete the .env the install hook rendered: launcher profiles,
             and the launcher variables where they are still empty.
  harvest    the replacement for activate.py's API-key harvest: read the keys
             the services generated at first start and write the empty ones
             into the .env.

Both reuse the hooks' own functions (add_profiles, fill_empty_values,
harvest_key, fill_env, write_env), so the .env keeps rule 1 of install.py:
an existing value is never overwritten. Python stdlib only.
"""
import argparse
import configparser
import json
import os
import sys
import time

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.path.join(os.path.dirname(HERE), "hooks"))
sys.dont_write_bytecode = True

from activate import HARVEST, fill_env, harvest_key  # noqa: E402
from atomic_env import write_env  # noqa: E402
from install import add_profiles, fill_empty_values  # noqa: E402


def harvest_seerr(path):
    """main.apiKey of Seerr's settings.json, "" while it is not written yet."""
    try:
        with open(path) as fh:
            key = json.load(fh).get("main", {}).get("apiKey", "")
    except (OSError, ValueError, AttributeError):
        return ""
    return key.strip() if isinstance(key, str) else ""


def harvest_tautulli(path):
    """api_key of Tautulli's config.ini ([General]), "" while unavailable."""
    parser = configparser.ConfigParser(interpolation=None)
    try:
        parser.read(path)
        return parser.get("General", "api_key", fallback="").strip().strip("\"'")
    except (OSError, configparser.Error):
        return ""


def collect_keys(deploy):
    """Every key that can be read now, by .env variable name."""
    keys = {var: harvest_key(os.path.join(deploy, rel)) for var, rel in HARVEST.items()}
    keys["OVERSEERR_API_KEY"] = harvest_seerr(os.path.join(deploy, "overseerr", "settings.json"))
    keys["TAUTULLI_API_KEY"] = harvest_tautulli(os.path.join(deploy, "tautulli", "config.ini"))
    return keys


def read_env(path):
    with open(path) as fh:
        return fh.read()


def cmd_configure(args):
    text = read_env(args.env)
    text = add_profiles(text, [p for p in args.profiles.split(",") if p])
    values = dict(item.split("=", 1) for item in args.set)
    # Only a key the .env already declares is filled; the template declares
    # every launcher variable, so a missing one is a broken deployment.
    declared = {line.partition("=")[0].strip() for line in text.splitlines()
                if "=" in line and not line.lstrip().startswith("#")}
    missing = sorted(set(values) - declared)
    if missing:
        print(f"configure: not in {args.env}: {', '.join(missing)}", file=sys.stderr)
        return 1
    write_env(args.env, fill_empty_values(text, values))
    return 0


def cmd_harvest(args):
    deadline = time.monotonic() + args.timeout
    wanted = set(args.require) if args.require else set(HARVEST) | {"OVERSEERR_API_KEY"}
    while True:
        keys = collect_keys(args.deploy)
        text = read_env(args.env)
        write_env(args.env, fill_env(text, keys))
        pending = sorted(var for var in wanted if not keys[var])
        if not pending:
            break
        if time.monotonic() >= deadline:
            print(f"harvest: still missing after {args.timeout}s: {', '.join(pending)}",
                  file=sys.stderr)
            return 1
        time.sleep(args.interval)
    # Never print a key, only which ones were found.
    print("harvest: " + ", ".join(sorted(var for var, key in keys.items() if key)))
    return 0


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    sub = parser.add_subparsers(dest="command", required=True)
    conf = sub.add_parser("configure")
    conf.add_argument("--env", required=True)
    conf.add_argument("--profiles", default="")
    conf.add_argument("--set", action="append", default=[], metavar="KEY=VALUE")
    conf.set_defaults(func=cmd_configure)
    harv = sub.add_parser("harvest")
    harv.add_argument("--env", required=True)
    harv.add_argument("--deploy", required=True)
    harv.add_argument("--timeout", type=int, default=600)
    harv.add_argument("--interval", type=int, default=10)
    harv.add_argument("--require", action="append", default=[], metavar="VAR",
                      help="keys to wait for (default: Radarr, Sonarr, Prowlarr, Seerr)")
    harv.set_defaults(func=cmd_harvest)
    args = parser.parse_args()
    return args.func(args)


if __name__ == "__main__":
    sys.exit(main())
