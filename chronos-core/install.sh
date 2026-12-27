#!/usr/bin/env bash
set -euo pipefail

owner=${SUDO_USER:-}
if [[ $EUID -ne 0 || -z $owner || $owner == root || $owner == hermes || $owner == chronoscore ]]; then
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

groupadd -f chronos-mcp
groupadd -f chronos-approvers
if id -nG hermes | tr ' ' '\n' | grep -Ex 'chronos-approvers|sudo|wheel' >/dev/null; then
    printf '%s\n' 'The Hermes account must have neither owner review access nor Ubuntu administrator access.' >&2
    exit 1
fi
usermod -aG chronos-mcp hermes
usermod -aG chronos-approvers "$owner"

apt-get update
apt-get install --yes python3-venv socat tmux less
install -d -m 0755 "$app_dir"
python3 -m venv "$app_dir/venv"
"$app_dir/venv/bin/python" -m pip --isolated install --disable-pip-version-check --no-cache-dir -r "$source_dir/requirements.txt"

install -d -o chronoscore -g chronoscore -m 0750 /var/lib/chronos-core /var/lib/chronos-core/embeddings
stage_dir=$(mktemp -d "$app_dir/.install.XXXXXX")
trap 'rm -f -- "$stage_dir"/{approval.py,chronos.py,goals.py,notes.py,semantic.py,schema.sql,search.sql,requirements.txt}; rmdir -- "$stage_dir"' EXIT
chmod 0755 "$stage_dir"
app_files=(approval.py chronos.py goals.py notes.py semantic.py schema.sql search.sql requirements.txt)
for file in "${app_files[@]}"; do
    install -m 0644 "$source_dir/$file" "$stage_dir/"
done

runuser -u chronoscore -- "$app_dir/venv/bin/python" -B "$stage_dir/chronos.py" check
runuser -u chronoscore -- "$app_dir/venv/bin/python" -B "$stage_dir/chronos.py" init
runuser -u chronoscore -- "$app_dir/venv/bin/python" -B "$stage_dir/chronos.py" init-search

# Close old MCP workers before loading the approval boundary. Accepted sockets can outlive their listener.
for socket_unit in chronos-core.socket chronos-approval.socket; do
    if systemctl is-active --quiet "$socket_unit"; then
        systemctl stop "$socket_unit"
    fi
done
connections=$(systemctl list-units 'chronos-core@*.service' 'chronos-approval@*.service' --all --plain --no-legend --no-pager)
while read -r unit _; do
    if [[ -n $unit ]]; then
        systemctl stop "$unit"
    fi
done <<< "$connections"
for file in "${app_files[@]}"; do
    install -m 0644 "$stage_dir/$file" "$app_dir/"
done
install -d -o chronoscore -g chronos-vault -m 2750 "$vault/Goals" "$vault/Notes"
install -m 0755 "$source_dir/chronos-chat" /usr/local/bin/chronos-chat
install -m 0644 "$source_dir/chronos-chat.conf" "$app_dir/"

units=(chronos-core.socket chronos-core@.service chronos-approval.socket chronos-approval@.service
       chronos-draft-cleanup.service chronos-draft-cleanup.timer)
for unit in "${units[@]}"; do
    install -m 0644 "$source_dir/$unit" /etc/systemd/system/
done
systemctl daemon-reload
systemctl start chronos-draft-cleanup.service
systemctl enable --now chronos-core.socket chronos-approval.socket chronos-draft-cleanup.timer
systemctl is-active chronos-core.socket chronos-approval.socket chronos-draft-cleanup.timer
if ! runuser -u "$owner" -- test -w /run/chronos-approval.sock ||
   runuser -u hermes -- test -w /run/chronos-approval.sock; then
    systemctl disable --now chronos-approval.socket
    printf '%s\n' 'Owner review socket access check failed.' >&2
    exit 1
fi
printf '%s\n' 'Sign out of Ubuntu and back in to pick up owner review access. Start chronos-chat and press F8 to review proposals.'
