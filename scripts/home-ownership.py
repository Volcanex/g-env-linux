#!/usr/bin/env python3
"""Give root-owned files in a user's git checkouts back to that user. Runs as root from the
instance's jobs[] (`home-ownership-h2`).

A root `git pull`, `git commit` or build in /home/<user>/<repo> leaves root-owned objects and
files, and the owner's next git run fails (dubious ownership, permission denied). Each run:
  - with --install-guard, links scripts/git-root-guard as /usr/local/sbin/git, so root's git in
    a user's checkout runs as that user in the first place
  - for every git checkout directly under each --home (symlinked ones followed, each real path
    once), chowns to the home's owner: the checkout dir, everything under .git, and every path
    git does not ignore (tracked and untracked) plus its parent dirs, when root owns them.
Ignored paths (venvs, node_modules, service state, browser profiles) are left as they are: root
services own those on purpose. Prints what it changed and exits 0; only a crash fails the unit.
"""
from __future__ import annotations

import argparse
import os
import pwd
import subprocess
import sys
from pathlib import Path

REPO = Path(__file__).resolve().parent.parent
GUARD = REPO / 'scripts' / 'git-root-guard'
LINK = Path('/usr/local/sbin/git')


def install_guard():
    if LINK.is_symlink() and os.readlink(LINK) == str(GUARD):
        return False
    if LINK.exists() and not LINK.is_symlink():
        print(f'{LINK} is a real file; not replacing it', file=sys.stderr)
        return False
    tmp = LINK.with_name('.git-guard-tmp')
    tmp.unlink(missing_ok=True)
    tmp.symlink_to(GUARD)
    tmp.replace(LINK)
    return True


def checkouts(home: Path):
    seen = set()
    for d in sorted(home.iterdir()):
        try:
            real = d.resolve()
        except OSError:
            continue
        if real in seen or not real.is_dir() or not (real / '.git').exists():
            continue
        seen.add(real)
        yield d.name, real


def not_ignored(repo: Path):
    out = subprocess.run(['/usr/bin/git', '-c', f'safe.directory={repo}', '-C', str(repo), 'ls-files', '-z',
                          '--cached', '--others', '--exclude-standard'], capture_output=True)
    for rel in out.stdout.split(b'\0'):
        if rel:
            yield repo / os.fsdecode(rel)


def root_owned(paths):
    for p in paths:
        try:
            if os.lstat(p).st_uid == 0:
                yield p
        except OSError:
            pass


def fix(repo: Path, uid: int, gid: int, dry: bool):
    targets = {repo}
    gitdir = repo / '.git'
    if gitdir.is_dir():
        for base, dirs, files in os.walk(gitdir):
            targets.add(Path(base))
            targets.update(Path(base) / f for f in files)
    for p in not_ignored(repo):
        targets.add(p)
        targets.update(q for q in p.parents if repo in q.parents)
    bad = sorted(root_owned(targets))
    if not dry:
        for p in bad:
            try:
                os.lchown(p, uid, gid)
            except OSError as e:
                print(f'  could not chown {p}: {e}', file=sys.stderr)
    return bad


def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__.split('\n')[0])
    ap.add_argument('--home', action='append', type=Path, help='default: /home/gabriel')
    ap.add_argument('--install-guard', action='store_true')
    ap.add_argument('--dry-run', action='store_true')
    a = ap.parse_args(argv)
    if a.install_guard and not a.dry_run and install_guard():
        print(f'linked {LINK} -> {GUARD}')
    total = 0
    for home in a.home or [Path('/home/gabriel')]:
        st = home.stat()
        user = pwd.getpwuid(st.st_uid).pw_name
        for name, repo in checkouts(home):
            bad = fix(repo, st.st_uid, st.st_gid, a.dry_run)
            if bad:
                total += len(bad)
                print(f'{name}: {len(bad)} root-owned -> {user}' + (' (dry run)' if a.dry_run else ''))
    print(f'{total} paths {"would change" if a.dry_run else "changed"}')
    return 0


if __name__ == '__main__':
    sys.exit(main())
