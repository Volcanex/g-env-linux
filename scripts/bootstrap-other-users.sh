#!/usr/bin/env bash
# Run g-env's bootstrap-base.sh for the other agent user on this host, so every
# user that runs Claude or Codex gets ~/.agents/session-context.py and the rest of
# the wiring. genv-sync runs as one user (root on h, gabriel on h2); this runs as
# root from its ExecStartPost=+ and covers the other. Only root and gabriel:
# G Studio sandbox users must never receive Gabriel's context.
set -u
GENV=${1:?usage: bootstrap-other-users.sh GENV_DIR UNIT_USER}
UNIT_USER=${2:-}
rc=0
for user in root gabriel; do
  [ "$user" = "$UNIT_USER" ] && continue
  home=$(getent passwd "$user" | cut -d: -f6) || continue
  [ -d "$home/.claude" ] || [ -d "$home/.codex" ] || continue
  runuser -u "$user" -- env HOME="$home" bash "$GENV/bootstrap-base.sh" >/dev/null \
    || { echo "bootstrap-base failed for $user" >&2; rc=1; }
  [ -e "$home/.agents/session-context.py" ] || { echo "no session-context.py for $user" >&2; rc=1; }
done
exit $rc
