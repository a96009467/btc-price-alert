#!/bin/bash
# 由 OCI Run Command 以 root 身分在 btc-monitor 上執行：
# 1) 把新的（無密碼）公鑰加進 ubuntu 使用者的 authorized_keys
# 2) 順便回報 btc-monitor 服務與日誌狀態
PUBKEY="ssh-ed25519 AAAAC3NzaC1lZDI1NTE5AAAAIOnbCruKUo9qqceXGfdypwN3YIH3mOWlZiE/9o8BCqvG btc-monitor"

mkdir -p /home/ubuntu/.ssh
touch /home/ubuntu/.ssh/authorized_keys
grep -qF "$PUBKEY" /home/ubuntu/.ssh/authorized_keys || echo "$PUBKEY" >> /home/ubuntu/.ssh/authorized_keys
chown -R ubuntu:ubuntu /home/ubuntu/.ssh
chmod 700 /home/ubuntu/.ssh
chmod 600 /home/ubuntu/.ssh/authorized_keys
echo "AUTHORIZED_KEYS_LINES=$(wc -l < /home/ubuntu/.ssh/authorized_keys)"

echo "== unit =="
ls -l /etc/systemd/system/btc-monitor.service 2>&1
systemctl is-enabled btc-monitor 2>&1
systemctl is-active btc-monitor 2>&1

echo "== files =="
ls -l /opt/btc/ 2>&1

echo "== log tail =="
tail -n 20 /opt/btc/btc_live.log 2>&1

echo "== config keys =="
python3 - <<'PY' 2>&1
import json
try:
    c = json.load(open('/opt/btc/config.json'))
    print("keys:", sorted(c.keys()))
    print("thresholds:", len(c.get('alerts', c.get('thresholds', []))) if isinstance(c.get('alerts', c.get('thresholds')), list) else 'n/a')
except Exception as e:
    print("config read error:", e)
PY
