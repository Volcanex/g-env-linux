#!/usr/bin/env python3
"""Daily root-disk housekeeping and alarm. Runs as root from the instance's jobs[] (`disk-guard`).

Clears what regenerates, then checks the root filesystem:
  - installs systemd/g-tmp.tmpfiles.conf and systemd/g-journald.conf where the host's copy
    differs, so the limits live here and a hand edit is put back
  - `systemd-tmpfiles --clean` on that rule (pytest trees, stale test temps, package caches)
  - `journalctl --vacuum-size` down to the journald cap
  - `apt-get clean`
  - docker build cache and dangling (untagged) images older than a week, when docker answers;
    tagged images, containers and volumes are never touched
Then exits 1 when the filesystem is above --max-pct, listing its biggest directories, so the
job fails and g-cron pages. It deletes no data, database, repository or tagged image.
"""
from __future__ import annotations

import argparse
import filecmp
import shutil
import subprocess
import sys
from pathlib import Path

REPO = Path(__file__).resolve().parent.parent
INSTALLS = [
    (REPO / "systemd/g-tmp.tmpfiles.conf", Path("/etc/tmpfiles.d/g-tmp.conf")),
    (REPO / "systemd/g-journald.conf", Path("/etc/systemd/journald.conf.d/10-g-cap.conf")),
]
JOURNAL_CAP = "300M"
DOCKER_AGE = "168h"


def run(*cmd: str, timeout: int = 900) -> str:
    if not shutil.which(cmd[0]):
        return f"{cmd[0]}: not installed"
    try:
        p = subprocess.run(cmd, capture_output=True, text=True, timeout=timeout)
    except subprocess.TimeoutExpired:
        return f"{cmd[0]}: timed out"
    out = (p.stdout + p.stderr).strip().splitlines()
    return out[-1] if out else f"exit {p.returncode}"


def docker_up() -> bool:
    try:
        return bool(shutil.which("docker")) and subprocess.run(
            ["docker", "info"], capture_output=True, timeout=30).returncode == 0
    except subprocess.TimeoutExpired:
        return False


def used_pct(mount: str) -> float:
    u = shutil.disk_usage(mount)
    return 100 * u.used / u.total


def install() -> None:
    for src, dst in INSTALLS:
        if dst.exists() and filecmp.cmp(src, dst, shallow=False):
            continue
        dst.parent.mkdir(parents=True, exist_ok=True)
        shutil.copyfile(src, dst)
        dst.chmod(0o644)
        print(f"installed {dst}")


def biggest(mount: str) -> str:
    try:
        p = subprocess.run(["du", "-xh", "--max-depth=2", mount], capture_output=True, text=True, timeout=600)
    except subprocess.TimeoutExpired:
        return "du timed out"
    rows = [line.split("\t", 1) for line in p.stdout.splitlines() if "\t" in line]
    rows.sort(key=lambda r: _bytes(r[0]), reverse=True)
    return "\n".join(f"  {size:>6}  {path}" for size, path in rows[1:16])


def _bytes(size: str) -> float:
    units = {"K": 1e3, "M": 1e6, "G": 1e9, "T": 1e12}
    return float(size[:-1]) * units[size[-1]] if size[-1] in units else float(size)


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("--mount", default="/")
    ap.add_argument("--max-pct", type=float, default=80.0)
    args = ap.parse_args()
    before = used_pct(args.mount)
    install()
    print("tmpfiles:", run("systemd-tmpfiles", "--clean", str(INSTALLS[0][1])))
    print("journal:", run("journalctl", f"--vacuum-size={JOURNAL_CAP}"))
    print("apt:", run("apt-get", "clean"))
    if docker_up():
        print("docker builder:", run("docker", "builder", "prune", "-f", "--filter", f"until={DOCKER_AGE}"))
        print("docker images:", run("docker", "image", "prune", "-f", "--filter", f"until={DOCKER_AGE}"))
    after = used_pct(args.mount)
    print(f"{args.mount}: {before:.1f}% -> {after:.1f}% used (limit {args.max_pct:g}%)")
    if after > args.max_pct:
        print(f"{args.mount} is above {args.max_pct:g}%; biggest directories:\n{biggest(args.mount)}")
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
