#!/usr/bin/env bash
set -euo pipefail

domain=${1:-}
if [[ ! $domain =~ ^([a-zA-Z0-9]([a-zA-Z0-9-]*[a-zA-Z0-9])?\.)+[a-zA-Z]{2,63}$ ]]; then
    echo 'Usage: sudo bash deploy.sh your.domain.com'
    exit 2
fi
if [[ $EUID != 0 ]]; then
    echo 'Run with sudo.'
    exit 2
fi
. /etc/os-release
if [[ $ID != ubuntu || $VERSION_ID != 24.04 ]]; then
    echo 'This installer targets Ubuntu 24.04 LTS.'
    exit 2
fi

source_dir=$(cd -- "$(dirname -- "${BASH_SOURCE[0]}")" && pwd)
app=/opt/zhiyan-share
data=/var/lib/zhiyan-share
if [[ -e /etc/caddy/Caddyfile && ! -e $app/.caddy-managed ]]; then
    echo 'An existing Caddy configuration was found. Use a dedicated server.'
    exit 2
fi
export DEBIAN_FRONTEND=noninteractive
apt-get update
apt-get install -y python3-venv caddy curl
install -d -m 0755 "$app"
touch "$app/.caddy-managed"
install -d -o caddy -g caddy -m 0700 "$data"
cp -a "$source_dir/backend" "$source_dir/frontend" "$app/"
install -d -o caddy -g caddy "$app/docs" "$app/deliverables"
python3 -m venv "$app/venv"
"$app/venv/bin/pip" install -r "$app/backend/requirements-core.txt"
cat >/etc/systemd/system/zhiyan-share.service <<'UNIT'
[Unit]
Description=Zhiyan community dashboard
After=network.target

[Service]
User=caddy
Group=caddy
WorkingDirectory=/opt/zhiyan-share/backend
Environment=ZHIYAN_WEB_ONLY=1 ZHIYAN_REQUIRE_AUTH=1 ZHIYAN_DATA_DIR=/var/lib/zhiyan-share PYTHONDONTWRITEBYTECODE=1
ExecStart=/opt/zhiyan-share/venv/bin/python -m uvicorn app.main:app --host 127.0.0.1 --port 18080
Restart=on-failure
UMask=0077

[Install]
WantedBy=multi-user.target
UNIT
cat >/etc/caddy/Caddyfile <<CADDY
$domain {
    reverse_proxy 127.0.0.1:18080
}
CADDY
caddy validate --config /etc/caddy/Caddyfile --adapter caddyfile
systemctl daemon-reload
systemctl enable zhiyan-share caddy
systemctl restart zhiyan-share
systemctl restart caddy
curl --retry 15 --retry-connrefused --retry-delay 1 --fail --silent http://127.0.0.1:18080/api/health >/dev/null
echo "URL: https://$domain/"
runuser -u caddy -- env ZHIYAN_DATA_DIR="$data" PYTHONDONTWRITEBYTECODE=1 PYTHONPATH="$app/backend" "$app/venv/bin/python" -c "from app.auth import password; print('Password:', password())"
