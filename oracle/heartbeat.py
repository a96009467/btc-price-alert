#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""VM 心跳：每 5 分鐘往一個衍生的 ntfy 頻道丟一條靜音訊息。
頻道名 = btc-hb- + sha256(主警報 topic)[:16]，不寫死在公開 repo 裡。
"""
import json
import hashlib
import time
import subprocess
import urllib.request

CONFIG = "/opt/btc/config.json"


def main():
    with open(CONFIG, encoding="utf-8") as f:
        cfg = json.load(f)

    topic = "btc-hb-" + hashlib.sha256(cfg["ntfy_topic"].encode()).hexdigest()[:16]

    try:
        svc = subprocess.run(
            ["systemctl", "is-active", "btc-monitor"],
            capture_output=True, text=True, timeout=5,
        ).stdout.strip() or "unknown"
    except Exception:
        svc = "unknown"

    payload = json.dumps({
        "ok": svc == "active",
        "svc": svc,
        "host": "btc-monitor",
        "t": int(time.time()),
    }).encode("utf-8")

    req = urllib.request.Request(
        "{}/{}".format(cfg["ntfy_server"].rstrip("/"), topic),
        data=payload,
        headers={
            "Title": "hb",
            "Priority": "min",
            "Tags": "heartbeat",
            "Content-Type": "application/json",
        },
    )
    with urllib.request.urlopen(req, timeout=10) as r:
        r.read()
    print("heartbeat sent svc={}".format(svc))


if __name__ == "__main__":
    main()
