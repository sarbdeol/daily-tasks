#!/usr/bin/env bash
# Run ON the server (as root or with sudo) after the code is in /opt/taskapp.
# Idempotent: safe to re-run for updates.
set -euo pipefail

APP_DIR=/opt/taskapp
PORT=5007

echo ">> Ensuring python3 + venv are installed"
if command -v apt-get >/dev/null 2>&1; then
  apt-get update -y
  apt-get install -y python3 python3-venv python3-pip
fi

echo ">> Creating virtualenv + installing deps"
cd "$APP_DIR"
python3 -m venv venv
./venv/bin/pip install --upgrade pip
./venv/bin/pip install -r requirements.txt

if [ ! -f "$APP_DIR/.env" ]; then
  echo ">> No .env found — generating one (CHANGE ADMIN_PASSWORD if needed)"
  SECRET=$(python3 -c "import secrets; print(secrets.token_urlsafe(48))")
  cat > "$APP_DIR/.env" <<EOF
SECRET_KEY=$SECRET
ADMIN_USERNAME=admin
ADMIN_PASSWORD=admin123
ADMIN_NAME=Admin
TOKEN_DAYS=30
EOF
  chmod 600 "$APP_DIR/.env"
fi

echo ">> Installing systemd service"
cp "$APP_DIR/deploy/taskapp.service" /etc/systemd/system/taskapp.service
systemctl daemon-reload
systemctl enable taskapp
systemctl restart taskapp

echo ">> Opening firewall port $PORT (if ufw is active)"
if command -v ufw >/dev/null 2>&1 && ufw status | grep -q "Status: active"; then
  ufw allow "$PORT"/tcp || true
fi

sleep 1
systemctl --no-pager --full status taskapp | head -n 12 || true
echo ">> Done. App should be live on http://<server-ip>:$PORT"
