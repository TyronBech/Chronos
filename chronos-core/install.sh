#!/usr/bin/env bash
set -euo pipefail

if [[ $EUID -ne 0 ]]; then
    printf '%s\n' 'From your normal Ubuntu account, run: sudo bash install.sh' >&2
    exit 1
fi

source_dir=$(cd -- "$(dirname -- "${BASH_SOURCE[0]}")" && pwd)
app_dir=/opt/chronos-core
vault=/srv/chronos/vault

if ! id hermes >/dev/null || ! id chronoscore >/dev/null || ! getent group chronos-vault >/dev/null; then
    printf '%s\n' 'Complete the Hermes, PostgreSQL, and Obsidian account setup first.' >&2
    exit 1
fi
if [[ ! -d $vault ]]; then
    printf 'Vault folder missing: %s\n' "$vault" >&2
    exit 1
fi

apt-get update
apt-get install --yes python3-venv socat
install -d -m 0755 "$app_dir"
install -m 0644 "$source_dir/chronos.py" "$source_dir/goals.py" "$source_dir/schema.sql" "$source_dir/requirements.txt" "$app_dir/"
python3 -m venv "$app_dir/venv"
"$app_dir/venv/bin/python" -m pip --isolated install --disable-pip-version-check --no-cache-dir -r "$app_dir/requirements.txt"

runuser -u chronoscore -- "$app_dir/venv/bin/python" "$app_dir/chronos.py" check
runuser -u chronoscore -- "$app_dir/venv/bin/python" "$app_dir/chronos.py" init
groupadd -f chronos-mcp
usermod -aG chronos-mcp hermes
install -d -o chronoscore -g chronos-vault -m 2750 "$vault/Goals"

install -m 0644 "$source_dir/chronos-core.socket" "$source_dir/chronos-core@.service" /etc/systemd/system/
systemctl daemon-reload
systemctl enable --now chronos-core.socket
systemctl is-active chronos-core.socket
printf '%s\n' 'Chronos Core is listening on its VM-only Unix socket. Open a new Hermes login shell before adding the MCP connection.'
