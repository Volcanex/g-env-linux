#!/usr/bin/env bash
# Bootstrap Linux server: calls the g-env base layer then adds Linux-specific wiring.
# Idempotent, so safe to re-run. Tested on Ubuntu 22.04/24.04.
# Run as the user who will run Claude Code on this host.
set -euo pipefail

REPO="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
PARENT="$(dirname "$REPO")"
# g-env: G_ENV, then the legacy GENV_DIR, then a sibling g-env, then a legacy sibling genv.
G_ENV="${G_ENV:-${GENV_DIR:-}}"
if [[ -z "$G_ENV" ]]; then
  G_ENV="$PARENT/g-env"
  if [[ ! -e "$G_ENV" && -d "$PARENT/genv" ]]; then G_ENV="$PARENT/genv"; fi
fi

# Pull g-env if not present
if [[ ! -e "$G_ENV/.git" ]]; then
  echo "g-env not found at $G_ENV; cloning..."
  git clone https://github.com/Volcanex/g-env "$G_ENV"
fi

# Run the platform-agnostic base layer first
bash "$G_ENV/bootstrap-base.sh"

link() {
  local src="$1" dst="$2"
  mkdir -p "$(dirname "$dst")"
  if [[ -L "$dst" ]]; then rm "$dst"
  elif [[ -e "$dst" ]]; then mv "$dst" "$dst.backup.$(date +%s)"; fi
  ln -s "$src" "$dst"
  echo "linked $dst -> $src"
}

# Shell, only if zsh is installed
if command -v zsh &>/dev/null; then
  link "$REPO/zsh/zshrc" "$HOME/.zshrc"
else
  echo "zsh not found, skipping .zshrc"
fi

# SSH config: the ssh/config row of g-env's overlay table. The instance's
# env/ssh/config replaces the framework default whole. Keys live at their own
# paths and are never linked from here. A g-env without g-instance has no instance.
INSTANCE=""
if [[ -x "$G_ENV/bin/g-instance" ]]; then INSTANCE="$("$G_ENV/bin/g-instance" 2>/dev/null)"; fi
SSH_CONFIG="$REPO/ssh/config"
if [[ -n "$INSTANCE" && -f "$INSTANCE/env/ssh/config" ]]; then SSH_CONFIG="$INSTANCE/env/ssh/config"; fi
if [[ -f "$SSH_CONFIG" ]]; then
  mkdir -p "$HOME/.ssh"
  chmod 700 "$HOME/.ssh"
  link "$SSH_CONFIG" "$HOME/.ssh/config"
fi

# settings.local.json: create from example if not present
LOCAL="$HOME/.claude/settings.local.json"
if [[ ! -f "$LOCAL" ]]; then
  cp "$REPO/claude/settings.local.linux.json" "$LOCAL"
  echo "created $LOCAL from linux defaults"
fi

# Skills are tracked directly in g-env (skills/) and symlinked by
# bootstrap-base.sh, with no sync step. To refresh pinned upstream skills, run
# scripts/vendor-skills.sh manually.

# Playwright MCP: install Chromium for headless browser testing
if command -v npx &>/dev/null; then
  echo "installing Playwright Chromium (headless)..."
  npx playwright install chromium 2>&1 | tail -2
else
  echo "npx not found, skipping Playwright Chromium install"
fi

# Install self-maintaining systemd timer (requires sudo / running as root)
if command -v systemctl &>/dev/null; then
  UNIT_DIR="/etc/systemd/system"
  GENV_LINUX_DIR="$REPO"
  GENV_BASE_DIR="$G_ENV"

  # Stamp real paths into the service unit
  sed \
    -e "s|__GENV_DIR__|$GENV_BASE_DIR|g" \
    -e "s|__GENV_LINUX_DIR__|$GENV_LINUX_DIR|g" \
    -e "s|__USER__|$(whoami)|g" \
    "$REPO/systemd/genv-sync.service.template" > "$UNIT_DIR/genv-sync.service"

  cp "$REPO/systemd/genv-sync.timer" "$UNIT_DIR/genv-sync.timer"

  systemctl daemon-reload
  systemctl enable --now genv-sync.timer
  echo "genv-sync.timer installed and enabled"
else
  echo "systemd not found, skipping timer install"
fi

# Temp-file ageing (code, not a cron agent): systemd-tmpfiles-clean.timer reads it daily.
if [[ "${EUID:-$(id -u)}" -eq 0 ]] && command -v systemd-tmpfiles &>/dev/null; then
  install -m 644 "$REPO/systemd/g-tmp.tmpfiles.conf" /etc/tmpfiles.d/g-tmp.conf
  systemd-tmpfiles --clean /etc/tmpfiles.d/g-tmp.conf || true
  echo "tmpfiles rule g-tmp.conf installed"
  install -D -m 644 "$REPO/systemd/g-journald.conf" /etc/systemd/journald.conf.d/10-g-cap.conf
  echo "journald cap 10-g-cap.conf installed"
fi

# Guidance mirroring runs in g-env's bootstrap-base.sh, which genv-sync runs daily. The
# five-minute root cron that used to do it was retired on 2026-10-13 (no cron jobs), so
# remove its line under either marker and the older genv-mirror-claude.timer if present.
if [[ "${EUID:-$(id -u)}" -eq 0 ]] && command -v crontab >/dev/null; then
  if crontab -l 2>/dev/null | grep -qF -e '# g-env-mirror-claude' -e '# genv-mirror-claude'; then
    CRON_TMP="$(mktemp)"
    crontab -l | grep -vF -e '# g-env-mirror-claude' -e '# genv-mirror-claude' > "$CRON_TMP" || true
    crontab "$CRON_TMP"
    rm -f "$CRON_TMP"
    echo "removed the retired guidance mirror cron"
  fi
  if command -v systemctl >/dev/null && [[ -e /etc/systemd/system/genv-mirror-claude.timer ]]; then
    systemctl disable --now genv-mirror-claude.timer >/dev/null 2>&1 || true
    rm -f /etc/systemd/system/genv-mirror-claude.service /etc/systemd/system/genv-mirror-claude.timer
    systemctl daemon-reload
  fi
fi

echo
echo "g-env-linux: done${INSTANCE:+ (instance $INSTANCE)}."
