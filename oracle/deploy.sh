#!/bin/bash
set -u
echo "== before =="
ls -la /opt/btc
systemctl cat btc-monitor 2>&1 | sed -n '1,15p'
TARGET=$(systemctl show btc-monitor -p ExecStart --value | grep -o '/opt/btc/[^ ]*\.py' | head -1)
[ -z "$TARGET" ] && TARGET=/opt/btc/btc_monitor_live.py
echo "TARGET=$TARGET"

echo "== fetch new =="
curl -sSL "https://raw.githubusercontent.com/a96009467/btc-price-alert/main/cloud/btc_monitor_live.py?t=$(date +%s)" -o /tmp/new.py
wc -c /tmp/new.py
python3 -c "import ast;ast.parse(open('/tmp/new.py').read());print('SYNTAX_OK')" || { echo "SYNTAX_BAD_ABORT"; exit 1; }

cp "$TARGET" /opt/btc/btc_monitor_live.py.bak
cp /tmp/new.py "$TARGET"
chmod 644 "$TARGET"

echo "== alerts in new file =="
grep -n '"key": "' "$TARGET"

echo "== restart =="
systemctl restart btc-monitor
sleep 6
if systemctl is-active --quiet btc-monitor; then
  echo "SERVICE_ACTIVE"
else
  echo "SERVICE_DEAD_ROLLBACK"
  cp /opt/btc/btc_monitor_live.py.bak "$TARGET"
  systemctl restart btc-monitor
  sleep 3
  systemctl is-active btc-monitor
fi
echo "== log tail =="
tail -12 /opt/btc/btc_live.log 2>/dev/null
