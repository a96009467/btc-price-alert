#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""VM 監控看門狗：
讀 ntfy 心跳頻道，若最後心跳超過門檻就推播（ntfy + Discord，不碰 Bark）；
恢復時推一條恢復通知。狀態存在 repo 的 hb_state.json，避免重複轟炸。

用法：python3 oracle/watchdog.py --state hb_state.json [--dry-run]
環境變數：NTFY_TOPIC（主警報 topic）、NTFY_SERVER（預設 https://ntfy.sh）、
          DISCORD_WEBHOOK
"""
import argparse
import hashlib
import json
import os
import sys
import time
import urllib.parse
import urllib.request

NTFY_SERVER = os.environ.get("NTFY_SERVER", "https://ntfy.sh").rstrip("/")
MAIN_TOPIC = os.environ.get("NTFY_TOPIC", "")
DISCORD = os.environ.get("DISCORD_WEBHOOK", "")
STALE_SECONDS = 900          # 15 分鐘沒心跳 = 掛了
REALERT_SECONDS = 6 * 3600   # 掛著期間每 6 小時再提醒一次


def hb_topic():
    return "btc-hb-" + hashlib.sha256(MAIN_TOPIC.encode()).hexdigest()[:16]


def fetch_messages(topic, since="2h"):
    url = "{}/{}/json?poll=1&since={}".format(NTFY_SERVER, topic, since)
    req = urllib.request.Request(url, headers={"User-Agent": "btc-watchdog/1.0"})
    with urllib.request.urlopen(req, timeout=20) as r:
        raw = r.read().decode("utf-8", "replace")
    out = []
    for line in raw.splitlines():
        line = line.strip()
        if not line.startswith("{"):
            continue
        try:
            d = json.loads(line)
        except Exception:
            continue
        if d.get("event") == "message":
            out.append(d)
    out.sort(key=lambda d: d.get("time", 0))
    return out


def _hdr(s):
    """HTTP 標頭只能用 latin-1；這裡讓中文/emoji 以 UTF-8 位元組送出。"""
    return s.encode("utf-8").decode("latin-1")


def ntfy_push(title, body, priority=5, tags="warning", topic=None):
    t = urllib.parse.quote(topic or MAIN_TOPIC)
    req = urllib.request.Request(
        "{}/{}".format(NTFY_SERVER, t),
        data=body.encode("utf-8"),
        headers={"Title": _hdr(title), "Priority": str(priority), "Tags": tags},
    )
    with urllib.request.urlopen(req, timeout=15) as r:
        r.read()


def discord_push(content):
    if not DISCORD:
        return
    body = json.dumps({"content": content, "username": "BTC 監控看門狗"}).encode()
    req = urllib.request.Request(
        DISCORD, data=body,
        headers={"Content-Type": "application/json", "User-Agent": "btc-watchdog/1.0"},
    )
    with urllib.request.urlopen(req, timeout=15) as r:
        r.read()


def load_state(path):
    try:
        with open(path, encoding="utf-8") as f:
            return json.load(f)
    except Exception:
        return {"down": False, "since": 0, "last_alert": 0}


def save_state(path, st):
    with open(path, "w", encoding="utf-8") as f:
        json.dump(st, f)


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--state", default="hb_state.json")
    ap.add_argument("--dry-run", action="store_true")
    ap.add_argument("--stale-seconds", type=int, default=STALE_SECONDS)
    ap.add_argument("--test-push", action="store_true", help="發一條測試訊息到 ntfy 與 Discord")
    args = ap.parse_args()

    if not MAIN_TOPIC:
        print("缺少 NTFY_TOPIC")
        return 2

    if args.test_push:
        msg = "🔔 這是看門狗測試訊息，收到代表異常告警通道正常。"
        print("發送測試:", msg)
        try:
            ntfy_push("🔔 看門狗測試", msg, priority=4, tags="bell")
            print("ntfy 成功")
        except Exception as e:
            print("ntfy 失敗:", e)
        try:
            discord_push(msg)
            print("Discord 成功")
        except Exception as e:
            print("Discord 失敗:", e)
        return 0

    st = load_state(args.state)
    now = int(time.time())

    try:
        msgs = fetch_messages(hb_topic())
        last = msgs[-1]["time"] if msgs else 0
    except Exception as e:
        print("讀心跳頻道失敗，跳過本輪（不誤報）: {}".format(e))
        return 0

    age = now - last if last else None
    print("最後心跳: {}｜距今 {} 秒｜狀態 down={}".format(
        time.strftime("%Y-%m-%d %H:%M:%S", time.localtime(last)) if last else "無",
        age if age is not None else "N/A", st.get("down")))

    down = (age is None) or (age > args.stale_seconds)

    if down:
        first = not st.get("down")
        remind = now - st.get("last_alert", 0) > REALERT_SECONDS
        if first or remind:
            mins = "從未收到" if age is None else "{} 分鐘".format(age // 60)
            title = "⚠️ BTC 監控疑似停止"
            body = "已經 {} 沒有心跳。\nVM: 129.203.142.83\n最後心跳: {}".format(
                mins,
                time.strftime("%m-%d %H:%M", time.localtime(last)) if last else "無")
            print("→ 推播:", title, "|", body.replace("\n", " "))
            if not args.dry_run:
                try:
                    ntfy_push(title, body, priority=5, tags="rotating_light")
                except Exception as e:
                    print("ntfy 推播失敗:", e)
                try:
                    discord_push("⚠️ **BTC 監控疑似停止**\n已經 {} 沒有心跳。\n最後心跳: {}".format(
                        mins,
                        time.strftime("%m-%d %H:%M", time.localtime(last)) if last else "無"))
                except Exception as e:
                    print("Discord 推播失敗:", e)
            st["down"] = True
            st["since"] = st.get("since") or now
            st["last_alert"] = now
            if not args.dry_run:
                save_state(args.state, st)
        else:
            print("→ 仍在停機中，距離上次提醒未滿 6 小時，不重複推")
    else:
        if st.get("down"):
            mins_down = max(1, (now - st.get("since", now)) // 60)
            body = "監控已恢復，中斷約 {} 分鐘。".format(mins_down)
            print("→ 推播恢復:", body)
            if not args.dry_run:
                try:
                    ntfy_push("✅ BTC 監控已恢復", body, priority=4, tags="white_check_mark")
                except Exception as e:
                    print("ntfy 推播失敗:", e)
                try:
                    discord_push("✅ **BTC 監控已恢復**\n" + body)
                except Exception as e:
                    print("Discord 推播失敗:", e)
            st = {"down": False, "since": 0, "last_alert": 0}
            if not args.dry_run:
                save_state(args.state, st)
        else:
            print("→ 正常，不推播")
    return 0


if __name__ == "__main__":
    sys.exit(main())
