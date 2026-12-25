#!/bin/bash
# Установка и обновление бота онлайн-записи (Ubuntu). Запуск: bash install.sh
# Свой адрес сайта (необязательно): bash install.sh moy-sayt.com
# «Мониторинг» (vadim-helper, vadim-social) этот скрипт не трогает.
set -e
export DEBIAN_FRONTEND=noninteractive NEEDRESTART_MODE=a
cd "$(dirname "$0")"
DIR="$(pwd)"
PARENT="$(dirname "$DIR")"
PY="$DIR/venv/bin/python"

if [ "$(id -u)" != 0 ]; then echo "Запустите от имени root."; exit 1; fi
if ss -ltnpH '( sport = :80 or sport = :443 )' | grep -qv caddy; then
  echo "На сервере уже работает другой сайт (порт 80 или 443 занят)."
  echo "Я ничего не менял. Пришлите Claude снимок этого экрана."
  ss -ltnpH '( sport = :80 or sport = :443 )'
  exit 1
fi

echo "=== 1/4 Устанавливаю программы (1-3 минуты) ==="
apt-get update -y -qq
apt-get install -y -qq python3 python3-venv python3-pip caddy curl > /dev/null
[ -x "$PY" ] || python3 -m venv venv
venv/bin/pip install -q --disable-pip-version-check -r requirements.txt

echo "=== 2/4 Код бота ==="
OLD="$(sed -n 's|^BASE_URL=https://||p' .env.booking 2>/dev/null || true)"
if [ -n "$1" ]; then
  HOSTS="$1"
elif [ -n "$OLD" ]; then
  HOSTS="$OLD"
else
  IP="$(curl -4 -sf -m 5 http://169.254.169.254/metadata/v1/interfaces/public/0/ipv4/address || curl -4 -sf -m 10 https://api.ipify.org || true)"
  if ! [[ "$IP" =~ ^[0-9.]+$ ]]; then echo "Не смог узнать адрес сервера. Пришлите Claude снимок экрана."; exit 1; fi
  # Бесплатные адреса, которые сами указывают на этот сервер. Второй запасной.
  HOSTS="${IP//./-}.sslip.io ${IP//./-}.nip.io"
fi
"$PY" app.py setup "https://${HOSTS%% *}"

cat > /etc/systemd/system/vadim-booking.service <<UNIT
[Unit]
Description=Vadim booking bot
After=network-online.target
Wants=network-online.target

[Service]
WorkingDirectory=$DIR
ExecStart=$PY $DIR/app.py
Restart=always
RestartSec=10
NoNewPrivileges=yes
CapabilityBoundingSet=
PrivateTmp=yes
ProtectSystem=strict
ReadWritePaths=$DIR/data
InaccessiblePaths=-$PARENT/.env -$PARENT/.env.social -$PARENT/data -$PARENT/data_social -/root/.ssh

[Install]
WantedBy=multi-user.target
UNIT
mkdir -p data
systemctl daemon-reload
systemctl enable -q vadim-booking
systemctl restart vadim-booking

echo "=== 3/4 Защищённый адрес https (до 2 минут) ==="
if ufw status 2>/dev/null | grep -q "Status: active"; then ufw allow 80/tcp > /dev/null; ufw allow 443/tcp > /dev/null; fi
[ -f /etc/caddy/Caddyfile.before-booking ] || cp /etc/caddy/Caddyfile /etc/caddy/Caddyfile.before-booking 2>/dev/null || true
GOOD=""
for HOST in $HOSTS; do
  printf '%s {\n\tencode gzip\n\treverse_proxy 127.0.0.1:8095\n}\n' "$HOST" > /etc/caddy/Caddyfile
  systemctl enable -q caddy
  systemctl restart caddy
  for _ in $(seq 1 20); do
    if curl -sf -m 5 "https://$HOST/health" | grep -q "booking ok"; then GOOD="$HOST"; break 2; fi
    sleep 3
  done
done
if [ -z "$GOOD" ]; then
  echo "Не получилось включить адрес https. Пришлите Claude снимок этого экрана:"
  systemctl --no-pager status vadim-booking | head -4 || true
  journalctl -u vadim-booking -n 5 --no-pager || true
  journalctl -u caddy -n 200 --no-pager | grep -iE 'error|challenge|rate' | tail -5 | cut -c1-400 || true
  exit 1
fi
if [ "$GOOD" != "${HOSTS%% *}" ]; then
  "$PY" app.py setup "https://$GOOD"
  systemctl restart vadim-booking
fi

echo "=== 4/4 Проверка ==="
systemctl is-active --quiet vadim-booking && echo "✅ Бот записи работает: https://$GOOD"
if "$PY" app.py has-owner; then
  echo "✅ Обновлено. Записи и настройки сохранены."
else
  "$PY" app.py owner
fi
