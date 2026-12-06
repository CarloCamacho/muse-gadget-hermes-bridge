#!/usr/bin/env python3
"""Validate a musegadget commands.d directory using the SDK's own parser.

musegadget silently skips a command file it does not like — it logs a warning
and carries on — so a typo shows up as a tool that simply never appears to
Muse. This runs the same validation the service does, prints each spec, and
exits non-zero if any file would be skipped.

    python3 validate_commands.py [/etc/musegadget/commands.d]
"""

from __future__ import annotations

import argparse
import importlib.util
import json
import logging
import sys
import urllib.request
from pathlib import Path

SDK_URL = ("https://raw.githubusercontent.com/facebookincubator/muse-gadget-sdk/"
           "main/linux/src/musegadget/commands.py")
BUDGET = 256 * 1024


def load_sdk(cache: Path):
    cache.mkdir(parents=True, exist_ok=True)
    path = cache / "commands.py"
    if not path.exists():
        print(f"fetching the SDK parser into {path}")
        path.write_bytes(urllib.request.urlopen(SDK_URL, timeout=30).read())
    spec = importlib.util.spec_from_file_location("mg_commands", path)
    module = importlib.util.module_from_spec(spec)
    # dataclasses resolve their module through sys.modules during class creation
    sys.modules["mg_commands"] = module
    spec.loader.exec_module(module)
    return module


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("directory", nargs="?", default="/etc/musegadget/commands.d")
    ap.add_argument("--cache", default=str(Path.home() / ".cache" / "muse-sdk"))
    args = ap.parse_args()

    logging.basicConfig(level=logging.WARNING, format="  skipped: %(message)s")
    directory = Path(args.directory)
    if not directory.is_dir():
        print(f"no such directory: {directory}")
        return 1

    on_disk = sorted(p.name for p in directory.glob("*.json"))
    sdk = load_sdk(Path(args.cache))
    commands = sdk.load(directory)
    loaded = {c.name + ".json" for c in commands}

    for command in commands:
        spec = json.dumps(command.spec)
        print(f"{command.name:20} {len(spec):5} bytes  timeout {command.timeout_ms:>6} ms")
        print(f"{'':20} argv {command.argv}")
        for kind in ("required", "optional"):
            for name, param in getattr(command, kind).items():
                print(f"{'':20}   {kind:8} {name}: {param['type']}")

    missing = [name for name in on_disk if name not in loaded]
    total = len(json.dumps({c.name: c.spec for c in commands}))
    print(f"\n{len(commands)} of {len(on_disk)} files valid; "
          f"{total} bytes of the {BUDGET} registration budget "
          f"({total / BUDGET:.1%})")

    if missing:
        print("would be skipped by the service: " + ", ".join(missing))
        return 1
    if not on_disk:
        print(f"warning: {directory} holds no *.json command files")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
