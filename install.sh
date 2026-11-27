#!/bin/bash
# Установка помощника на сервер (Ubuntu). Запуск: bash install.sh
set -e
export DEBIAN_FRONTEND=noninteractive NEEDRESTART_MODE=a
cd "$(dirname "$0")"
DIR="$(pwd)"

echo "=== 1/3 Устанавливаю Python ==="
apt-get update -y -qq
apt-get install -y -qq python3 python3-venv python3-pip > /dev/null
python3 -m venv venv
venv/bin/pip install -q --upgrade pip
venv/bin/pip install -q -r requirements.txt

echo "=== 2/3 Настройка ключей и вход в запасной аккаунт ==="
if [ ! -f .env ] || [ ! -f data/spare.session ]; then
  venv/bin/python app.py setup
fi

echo "=== 3/3 Включаю круглосуточную работу ==="
cat > /etc/systemd/system/vadim-helper.service <<UNIT
[Unit]
Description=Vadim Telegram helper
After=network-online.target

[Service]
WorkingDirectory=$DIR
ExecStart=$DIR/venv/bin/python $DIR/app.py
Restart=always
RestartSec=15

[Install]
WantedBy=multi-user.target
UNIT
systemctl daemon-reload
systemctl enable --now vadim-helper
sleep 5
systemctl --no-pager status vadim-helper | head -5
echo
echo "✅ Готово! Откройте своего бота в Telegram и нажмите «Старт»."
