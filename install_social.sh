#!/bin/bash
# Установка бота «Мониторинг соцсетей». Запуск: bash install_social.sh
set -e
cd "$(dirname "$0")"
DIR="$(pwd)"

if [ ! -x venv/bin/python ]; then
  echo "Не нашёл программу «Мониторинга» в этой папке. Запускайте в /root/monitoring-helper"
  exit 1
fi

echo "=== 1/2 Код нового бота ==="
venv/bin/python social.py setup

echo "=== 2/2 Включаю круглосуточную работу ==="
cat > /etc/systemd/system/vadim-social.service <<UNIT
[Unit]
Description=Vadim social monitor (Threads, Instagram, Reddit)
After=network-online.target

[Service]
WorkingDirectory=$DIR
ExecStart=$DIR/venv/bin/python $DIR/social.py
Restart=always
RestartSec=30

[Install]
WantedBy=multi-user.target
UNIT
systemctl daemon-reload
systemctl enable --now vadim-social
sleep 5
systemctl --no-pager status vadim-social | head -5
echo
echo "✅ Готово! Откройте нового бота в Telegram и нажмите «Старт»."
