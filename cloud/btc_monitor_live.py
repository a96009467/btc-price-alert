#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
BTC 實時價格監控（常駐版 / 5 秒粒度）

特色
- 每 5 秒取一次價，5 秒窗口才有真數據可算（GitHub Actions 版做不到）
- 14 條警報：5秒+50、5秒+100、10秒+50、10秒+100、15秒+100、30秒+150、1分+150、1分+200、
  2分+150、2分+300、3分+200、3分+400、5分+300、6分+350
- 漲跌雙向：上漲與下跌都推（每個窗口的漲、跌各自獨立武裝，互不干擾）
- 全部 critical（手機靜音也會響），14 種 Bark 鈴聲互不重複且都是內建音效
- 雙通道同時推：Bark / Discord
- 零第三方依賴（只用 Python 標準庫），Windows / Linux / macOS 都能跑

用法
  python btc_monitor_live.py              正常運行
  python btc_monitor_live.py --dry-run    正常取價、但不發任何通知（驗證用）
  python btc_monitor_live.py --selftest   跑離線單元測試
"""

import json
import math
import os
import sys
import threading
import time
import urllib.parse
import urllib.request
from datetime import datetime, timedelta, timezone

# ============================ 設定區（要改就改這裡） ============================

# 憑證不寫死在檔案裡（這個 repo 是公開的）：優先用環境變數（GitHub Secrets），
# 本機執行時則讀同目錄的 config.json。
_CONFIG_FILE = os.path.join(os.path.dirname(os.path.abspath(__file__)), "config.json")
_FILE_CONF = {}
try:
    if os.path.exists(_CONFIG_FILE):
        with open(_CONFIG_FILE, "r", encoding="utf-8") as _f:
            _FILE_CONF = json.load(_f)
except Exception:
    _FILE_CONF = {}


def _pick(env_name, key, default=""):
    return os.environ.get(env_name) or _FILE_CONF.get(key) or default


CONFIG = {
    # Bark
    "bark_server": _pick("BARK_SERVER", "bark_server", "https://api.day.app"),
    "bark_key": _pick("BARK_KEY", "bark_key"),
    # Discord
    "discord_webhook": _pick("DISCORD_WEBHOOK", "discord_webhook"),
    # 取價間隔（秒）
    "poll_seconds": 5,
    # 啟動時是否推一條「已啟動」確認（只在第一次、沒有 state 時推）
    "startup_push": True,
    # K 線頁面
    "kline_url": "https://a96009467.github.io/btc-price-alert/",
}

TZ = timezone(timedelta(hours=8))

# 警報表：seconds=回看秒數, thresh=門檻(USDT，漲跌雙向共用同一門檻), sound=Bark 內建鈴聲(互不重複)
ALERTS = [
    {"key": "5s50",  "seconds": 5,   "thresh": 50,  "sound": "up",      "group": "5秒小幅上漲", "emoji": "🔼", "label": "5秒",   "word": "上漲", "tags": "up",              "okx": True},
    {"key": "5s",    "seconds": 5,   "thresh": 100, "sound": "keys",  "group": "5秒暴漲",    "emoji": "⚡", "label": "5秒",   "word": "急漲", "tags": "zap",              "okx": True},
    {"key": "10s50", "seconds": 10,  "thresh": 50,  "sound": "popcorn", "group": "10秒小幅上漲","emoji": "🔺", "label": "10秒",  "word": "上漲", "tags": "up",              "okx": True},
    {"key": "10s",   "seconds": 10,  "thresh": 100, "sound": "ping",  "group": "10秒暴漲",   "emoji": "💥", "label": "10秒",  "word": "急漲", "tags": "boom",             "okx": True},
    {"key": "15s",   "seconds": 15,  "thresh": 100, "sound": "pulse", "group": "15秒暴漲",   "emoji": "🔥", "label": "15秒",  "word": "急漲", "tags": "fire",             "okx": True},
    {"key": "30s",   "seconds": 30,  "thresh": 150, "sound": "chime", "group": "30秒劇烈波動", "emoji": "🚨", "label": "30秒",  "word": "急漲", "tags": "rotating_light",   "okx": True},
    {"key": "1m150", "seconds": 60,  "thresh": 150, "sound": "glass", "group": "1分鐘波動",   "emoji": "🔔", "label": "1分鐘", "word": "急漲", "tags": "alarm_clock",      "okx": True},
    {"key": "1m200", "seconds": 60,  "thresh": 200, "sound": "alarm", "group": "1分鐘劇烈波動", "emoji": "🚨", "label": "1分鐘", "word": "猛漲", "tags": "rotating_light",   "okx": True},
    {"key": "2m150", "seconds": 120, "thresh": 150, "sound": "calypso", "group": "2分鐘上漲",  "emoji": "📈", "label": "2分鐘", "word": "急漲", "tags": "chart_increasing", "okx": True},
    {"key": "2m",    "seconds": 120, "thresh": 300, "sound": "horn",  "group": "2分鐘波動",   "emoji": "📈", "label": "2分鐘", "word": "急漲", "tags": "chart_increasing", "okx": True},
    {"key": "3m200", "seconds": 180, "thresh": 200, "sound": "tiptoes", "group": "3分鐘上漲",  "emoji": "🚀", "label": "3分鐘", "word": "急漲", "tags": "rocket",           "okx": True},
    {"key": "3m",    "seconds": 180, "thresh": 400, "sound": "bell",  "group": "3分鐘劇烈波動", "emoji": "🚀", "label": "3分鐘", "word": "猛漲", "tags": "rocket",           "okx": True},
    {"key": "5m",    "seconds": 300, "thresh": 300, "sound": "siren", "group": "5分鐘大幅上漲", "emoji": "🌋", "label": "5分鐘", "word": "急漲", "tags": "volcano",          "okx": True},
    {"key": "6m",    "seconds": 360, "thresh": 350, "sound": "submarine", "group": "6分鐘大幅上漲", "emoji": "🛰️", "label": "6分鐘", "word": "急漲", "tags": "satellite",        "okx": True},
]

# 版本號（供自動更新判斷新舊，每次改條件遞增）
VERSION = 19

# 歷史保留秒數（最長 6 分鐘窗口 + 120 秒緩衝）
KEEP_SECONDS = 480
# 重新武裝比例：漲/跌幅回落到門檻的這個比例以內，才會允許下一次同向警報
REARM_RATIO = 0.6

LOG_FILE = os.path.join(os.path.dirname(os.path.abspath(__file__)), "btc_live.log")


# ================================ 基礎工具 ================================

def log(msg):
    line = "[{}] {}".format(datetime.now(TZ).strftime("%Y-%m-%d %H:%M:%S"), msg)
    try:
        with open(LOG_FILE, "a", encoding="utf-8") as f:
            f.write(line + "\n")
    except Exception:
        pass
    try:
        if sys.stdout:
            print(line, flush=True)
    except Exception:
        pass


def http_json(url, data=None, timeout=6, headers=None):
    h = {"User-Agent": "btc-monitor-live/1.0"}
    if headers:
        h.update(headers)
    body = None
    if data is not None:
        body = json.dumps(data, ensure_ascii=False).encode("utf-8")
        h["Content-Type"] = "application/json; charset=utf-8"
    req = urllib.request.Request(url, data=body, headers=h, method=("POST" if body else "GET"))
    with urllib.request.urlopen(req, timeout=timeout) as r:
        raw = r.read().decode("utf-8", "replace")
    return json.loads(raw) if raw.strip() else {}


# ================================ 取價 ================================

def get_binance_price():
    """幣安：優先 data-api 鏡像（部分地區 api.binance.com 被封）"""
    urls = [
        "https://data-api.binance.vision/api/v3/ticker/price?symbol=BTCUSDT",
        "https://api.binance.com/api/v3/ticker/price?symbol=BTCUSDT",
    ]
    for u in urls:
        try:
            return float(http_json(u, timeout=4)["price"])
        except Exception:
            continue
    return None


def get_okx_price():
    try:
        d = http_json("https://www.okx.com/api/v5/market/ticker?instId=BTC-USDC", timeout=4)
        return float(d["data"][0]["last"])
    except Exception:
        return None


# ================================ 窗口判斷 ================================

def price_ago(history, seconds, field="binance", now=None):
    """取「N 秒前」最接近的採樣價（只取目標時刻之前的點）"""
    if not history:
        return None
    now = time.time() if now is None else now
    target = now - seconds
    best, best_d = None, 1e18
    for s in history:
        v = s.get(field)
        if v is None:
            continue
        if s["t"] > target:
            continue
        d = target - s["t"]
        if d < best_d:
            best_d, best = d, v
    # 容差：5 秒窗口至少放寬到 8 秒（採樣本身 5 秒一格）
    if best is None or best_d > max(seconds * 0.6, 8):
        return None
    return best


def evaluate(history, price, states, now=None):
    """回傳本輪應觸發的 [(alert, 過去價, 漲跌幅, "up"/"dn")]；漲跌都判斷"""
    now = time.time() if now is None else now
    fired = []
    for a in ALERTS:
        past = price_ago(history, a["seconds"], "binance", now)
        if past is None:
            continue
        chg = price - past
        # 漲、跌各自一份武裝狀態，互不干擾（大漲不該讓之後的大跌變成啞巴）
        su = states.setdefault(a["key"] + "|up", {"armed": True})
        sd = states.setdefault(a["key"] + "|dn", {"armed": True})

        if chg >= a["thresh"]:
            if su["armed"]:
                su["armed"] = False
                fired.append((a, past, chg, "up"))
        if chg < a["thresh"] * REARM_RATIO:
            su["armed"] = True

        if chg <= -a["thresh"]:
            if sd["armed"]:
                sd["armed"] = False
                fired.append((a, past, chg, "dn"))
        if chg > -a["thresh"] * REARM_RATIO:
            sd["armed"] = True
    return fired


# ================================ 推送 ================================

def send_bark(title, body, sound, group, url):
    if not CONFIG["bark_key"]:
        log("[Bark略過] 未設定 BARK_KEY")
        return
    try:
        q = urllib.parse.quote
        u = "{}/{}/{}/{}?group={}&sound={}&level=critical&ttl=600".format(
            CONFIG["bark_server"], CONFIG["bark_key"], q(title), q(body), q(group), q(sound)
        )
        if url:
            u += "&url=" + q(url)
        with urllib.request.urlopen(urllib.request.Request(u, headers={"User-Agent": "btc/1.0"}), timeout=8) as r:
            ok = json.loads(r.read().decode("utf-8", "replace")).get("code") == 200
        log("[Bark{}] {}".format("成功" if ok else "失敗", title))
    except Exception as e:
        log("[Bark錯誤] {}: {}".format(title, e))


def send_discord(title, body, url):
    if not CONFIG["discord_webhook"]:
        log("[Discord略過] 未設定 DISCORD_WEBHOOK")
        return
    try:
        content = "**{}**\n{}".format(title, body)
        if url:
            content += "\n" + url
        http_json(CONFIG["discord_webhook"], {"content": content}, timeout=8)
        log("[Discord成功] {}".format(title))
    except Exception as e:
        log("[Discord錯誤] {}: {}".format(title, e))


def push_all(title, body, sound="bell", group="BTC行情", tags="bell", url=None, dry_run=False):
    if dry_run:
        log("[DRY-RUN] 不推送 | {} | {} | sound={} group={}".format(
            title, body.replace("\n", " / "), sound, group))
        return
    url = url or CONFIG["kline_url"]
    # 雙通道並行（Bark + Discord），避免拖慢 5 秒循環
    ts = [
        threading.Thread(target=send_bark, args=(title, body, sound, group, url), daemon=True),
        threading.Thread(target=send_discord, args=(title, body, url), daemon=True),
    ]
    for t in ts:
        t.start()
    for t in ts:
        t.join(timeout=10)


# ================================ 通知內容 ================================

# 漲→跌的對照表（不能用逐字替換：上漲會變成「上跌」）
WORD_DN = {"上漲": "下跌", "急漲": "急跌", "猛漲": "猛跌"}


def word_down(w):
    return WORD_DN.get(w, w.replace("漲", "跌"))


def build_title(a, chg, d):
    """標題：上漲用原本的 emoji/字並在結尾加 ⬆️，下跌換成 📉＋「跌」字並加 ⬇️，數字取絕對值"""
    if d == "up":
        return "{} {}{} ${:,.0f} ⬆️".format(a["emoji"], a["label"], a["word"], chg)
    return "📉 {}{} ${:,.0f} ⬇️".format(a["label"], word_down(a["word"]), abs(chg))


def build_group(a, d):
    """Bark 分組：下跌時把「上漲/暴漲」換成「下跌/暴跌」"""
    if d == "up":
        return a["group"]
    return a["group"].replace("上漲", "下跌").replace("暴漲", "暴跌")


def build_body(past_label, past_price, now_price, okx_now, okx_past):
    lines = ["{}: ${:,.2f}".format(past_label, past_price)]
    lines.append("幣安: ${:,.2f}  ({:+,.0f})".format(now_price, now_price - past_price))
    if okx_now:
        if okx_past:
            lines.append("歐易: ${:,.2f}  ({:+,.0f})".format(okx_now, okx_now - okx_past))
        else:
            lines.append("歐易: ${:,.2f}".format(okx_now))
    return "\n".join(lines)


# ================================ 主循環 ================================

def load_state(path):
    if not path or not os.path.exists(path):
        return {}
    try:
        with open(path, "r", encoding="utf-8") as f:
            return json.load(f)
    except Exception:
        return {}


def save_state(path, history, states, next_start_at):
    if not path:
        return
    try:
        data = {
            "price_history": [{"t": float(x["t"]), "binance": x.get("binance"), "okx": x.get("okx")}
                              for x in history],
            "armed": {k: bool(v.get("armed", True)) for k, v in states.items()},
            "next_start_at": next_start_at,
            "updated_at": datetime.now(TZ).isoformat(),
        }
        tmp = path + ".tmp"
        with open(tmp, "w", encoding="utf-8") as f:
            json.dump(data, f, ensure_ascii=False, indent=1)
        os.replace(tmp, path)
    except Exception as e:
        log("[存檔錯誤] {}".format(e))


def run(dry_run=False, loop_seconds=None, state_path=None, gap=360):
    """loop_seconds=None 表示一直跑到被中斷；給了就是跑固定秒數後結束（雲端批次模式）
    gap：一輪的週期秒數（下一輪從本次啟動時間 + gap 起算）
    """
    now0 = time.time()
    st = load_state(state_path)
    first_run = not st.get("next_start_at")

    # 雲端批次模式：未到時間就直接結束，避免每分鐘重複開 job 造成排隊
    if state_path and st.get("next_start_at"):
        try:
            if now0 < float(st["next_start_at"]) - 5:
                log("未到執行時間（下次 {}），本次略過".format(
                    datetime.fromtimestamp(float(st["next_start_at"]), TZ).strftime("%H:%M:%S")))
                return 0
        except Exception:
            pass

    history = []
    for x in st.get("price_history", []) or []:
        try:
            history.append({"t": float(x["t"]), "binance": x.get("binance"), "okx": x.get("okx")})
        except Exception:
            continue
    history = [x for x in history if x["t"] > now0 - KEEP_SECONDS]

    states = {}
    for k, v in (st.get("armed") or {}).items():
        states[k] = {"armed": bool(v)}

    log("=" * 46)
    log("BTC 監控啟動（每 {} 秒取價，漲跌雙向）｜載入歷史 {} 筆{}".format(
        CONFIG["poll_seconds"], len(history), "" if loop_seconds is None else "｜本次跑 {} 秒".format(loop_seconds)))
    log("警報：{} 條漲跌雙向｜{}".format(
        len(ALERTS), "、".join("{}±${:.0f}".format(a["label"], a["thresh"]) for a in ALERTS)))

    if first_run and CONFIG["startup_push"]:
        price = get_binance_price() or get_okx_price()
        if price:
            push_all(
                "✅ BTC 雲端監控已啟動",
                "目前價格: ${:,.2f}\n漲跌雙向（±門檻都會通知）\n{} 條警報：{}".format(
                    price, len(ALERTS),
                    "、".join("{}±${:.0f}".format(a["label"], a["thresh"]) for a in ALERTS)),
                group="BTC 監控", dry_run=dry_run,
            )

    started = time.time()
    tick = 0
    next_at = time.time()
    while True:
        if loop_seconds is not None and time.time() - started >= loop_seconds:
            break
        try:
            next_at += CONFIG["poll_seconds"]
            t = time.time()
            p = get_binance_price()
            if p is None:
                p = get_okx_price()
                if p is None:
                    log("[取價失敗] 兩個來源都沒回應，跳過本輪")
                    time.sleep(max(0, next_at - time.time()))
                    continue
            okx = get_okx_price()

            history.append({"t": t, "binance": p, "okx": okx})
            history = [x for x in history if x["t"] > t - KEEP_SECONDS]

            for a, past, chg, d in evaluate(history, p, states, t):
                okx_past = price_ago(history, a["seconds"], "okx", t) if okx else None
                title = build_title(a, chg, d)
                body = build_body("{}前".format(a["label"]), past, p, okx, okx_past)
                push_all(title, body, sound=a["sound"], group=build_group(a, d),
                         tags=a["tags"], dry_run=dry_run)

            tick += 1
            if tick % 12 == 0:
                log("[行情] ${:,.2f}｜歐易{}｜歷史 {} 筆".format(
                    p, "正常" if okx else "未取得", len(history)))
                if state_path:
                    save_state(state_path, history, states, started + gap)

        except KeyboardInterrupt:
            break
        except Exception as e:
            log("[例外] {}: {}".format(type(e).__name__, e))

        wait = next_at - time.time()
        if wait < 0:
            next_at = time.time()
            wait = 0
        time.sleep(wait)

    if state_path:
        save_state(state_path, history, states, started + gap)
        log("[結束] 已存檔，本輪 {} 秒，週期 {} 秒".format(
            int(time.time() - started), gap))
    return 0


# ================================ 單元測試 ================================

def selftest():
    ok = True

    def mk(series):
        """series: [(忽略, 價格)] → 最後一點落在 now、往前每 5 秒一格"""
        now = 100000.0
        n = len(series)
        return [{"t": now - (n - 1 - i) * 5, "binance": v, "okx": v}
                for i, (_, v) in enumerate(series)], now

    def run_case(name, hist, price, now, expect_keys, preset_states=None):
        nonlocal ok
        states = preset_states or {}
        fired = [a["key"] + ("" if d == "up" else "↓")
                 for a, _, _, d in evaluate(hist, price, states, now)]
        good = fired == expect_keys
        ok = ok and good
        print(("  ✅ " if good else "  ❌ ") + name + " → 觸發 " + (str(fired) if fired else "無"))
        return states, fired

    print("\n[1] 鈴聲與設定檢查")
    sounds = [a["sound"] for a in ALERTS]
    uniq = len(set(sounds)) == len(sounds)
    ok = ok and uniq and len(ALERTS) == 14
    print("  " + ("✅" if uniq else "❌") + " 14 條警報、{} 種鈴聲（去重={}）".format(len(set(sounds)), uniq))
    over = [a["key"] for a in ALERTS if a["okx"]]
    print("  ✅ 全部 critical（推送層固定 level=critical）")

    print("\n[1b] 標題與分組格式")
    a5 = [x for x in ALERTS if x["key"] == "5s"][0]
    a50 = [x for x in ALERTS if x["key"] == "5s50"][0]
    t_up, t_dn = build_title(a5, 120, "up"), build_title(a5, -120, "dn")
    g_up, g_dn = build_group(a5, "up"), build_group(a5, "dn")
    t50_dn = build_title(a50, -67, "dn")
    good = t_up == "⚡ 5秒急漲 $120 ⬆️" and t_dn == "📉 5秒急跌 $120 ⬇️" \
        and g_up == "5秒暴漲" and g_dn == "5秒暴跌" \
        and t50_dn == "📉 5秒下跌 $67 ⬇️" \
        and "上跌" not in t50_dn and "上跌" not in t_dn
    ok = ok and good
    print(("  ✅ " if good else "  ❌ ") + "上漲『{}』／下跌『{}』／50檔下跌『{}』／分組『{}』『{}』".format(
        t_up, t_dn, t50_dn, g_up, g_dn))

    bad = []
    for a in ALERTS:
        t, g = build_title(a, -a["thresh"], "dn"), build_group(a, "dn")
        tu = build_title(a, a["thresh"], "up")
        if ("漲" in t) or ("漲" in g) or (not t.startswith("📉")) \
           or (not t.endswith("⬇️")) or (not tu.endswith("⬆️")):
            bad.append((a["key"], t, g, tu))
    good = not bad
    ok = ok and good
    print(("  ✅ " if good else "  ❌ ") + "14 條跌標題／跌分組全檢："
          + ("無「漲」字、跌以 📉⬇️ 包夾、漲以 ⬆️ 結尾" if good else str(bad)))

    print("\n[2] 5 秒 +120 → 短窗全響（50 點與 100 點門檻都滿足，屬正常）")
    hist, now = mk([(i * 5, 80000) for i in range(120)] + [(120, 80120)])
    run_case("5 秒 +120", hist, 80120, now, ["5s50", "5s", "10s50", "10s", "15s"])

    print("\n[3] 5 秒 +40（未達 50）→ 不觸發")
    hist, now = mk([(i * 5, 80000) for i in range(120)] + [(120, 80040)])
    run_case("5 秒 +40", hist, 80040, now, [])

    print("\n[3b] 5 秒 +80（只達 50 點門檻）→ 只響 5s50 與 10s50")
    hist, now = mk([(i * 5, 80000) for i in range(120)] + [(120, 80080)])
    run_case("5 秒 +80", hist, 80080, now, ["5s50", "10s50"])

    print("\n[4] 10 秒 +120（前兩個點都低）→ 觸發 5s 與 10s")
    hist, now = mk([(i * 5, 80000) for i in range(118)] + [(118, 80000), (119, 80000), (120, 80120)])
    run_case("10 秒 +120", hist, 80120, now, ["5s50", "5s", "10s50", "10s", "15s"])

    print("\n[4b] 15 秒 +120（前面點都低）→ 觸發 15s")
    hist, now = mk([(i * 5, 80000) for i in range(117)] + [(117, 80000), (118, 80000), (119, 80000), (120, 80120)])
    run_case("15 秒 +120", hist, 80120, now, ["5s50", "5s", "10s50", "10s", "15s"])

    print("\n[5] 小跌 -40（未達 50）→ 不推")
    hist, now = mk([(i * 5, 80000) for i in range(120)] + [(120, 79960)])
    run_case("5 秒 -40", hist, 79960, now, [])

    print("\n[5b] 急跌 -120 → 短窗的跌全部觸發")
    hist, now = mk([(i * 5, 80000) for i in range(120)] + [(120, 79880)])
    run_case("5 秒 -120", hist, 79880, now,
             ["5s50↓", "5s↓", "10s50↓", "10s↓", "15s↓"])

    print("\n[5c] 大跌不影響漲的武裝：先 -120 再 +120 仍要響漲")
    hist2 = hist + [{"t": now + 5, "binance": 80000, "okx": 80000},
                    {"t": now + 10, "binance": 80000, "okx": 80000},
                    {"t": now + 15, "binance": 80120, "okx": 80120}]
    strace = {}
    down = [a["key"] for a, _, _, d in evaluate(hist, 79880, strace, now) if d == "dn"]
    up_after = [a["key"] for a, _, _, d in evaluate(hist2, 80120, strace, now + 15) if d == "up"]
    good = down and "5s" in up_after and "5s50" in up_after
    ok = ok and good
    print(("  ✅ " if good else "  ❌ ") + "跌→平→漲 雙向獨立 → 跌觸發 " + str(down[:3])
          + " ／ 漲再觸發 " + str(up_after))

    print("\n[6] 持續上漲不重複響（武裝機制）")
    hist, now = mk([(i * 5, 80000) for i in range(120)] + [(120, 80120)])
    states, fired1 = run_case("第一次 +120", hist, 80120, now, ["5s50", "5s", "10s50", "10s", "15s"])
    fired2 = [a["key"] for a, _, _, _ in evaluate(hist, 80135, states, now + 5)]
    good = fired2 == []
    ok = ok and good
    print(("  ✅ " if good else "  ❌ ") + "第二輪仍在上方 → 不重複推 " + str(fired2))

    print("\n[7] 回落後再衝 → 重新武裝可再響")
    hist2 = hist + [{"t": now + 5, "binance": 80020, "okx": 80020},
                    {"t": now + 10, "binance": 80020, "okx": 80020},
                    {"t": now + 15, "binance": 80145, "okx": 80145}]
    fired3 = [a["key"] for a, _, _, _ in evaluate(hist2, 80145, states, now + 15)]
    good = "5s" in fired3
    ok = ok and good
    print(("  ✅ " if good else "  ❌ ") + "回落再衝 → " + str(fired3))

    print("\n[8] 各窗口門檻（單獨測）")
    cases = [
        ("5秒 +60", 5, 60, ["5s50"]),
        ("5秒 -60", 5, -60, ["5s50↓"]),
        ("1分鐘 -220", 60, -220, ["1m150↓", "1m200↓"]),
        ("10秒 +60", 10, 60, ["10s50"]),
        ("30秒 +150", 30, 150, ["30s"]),
        ("1分鐘 +160", 60, 160, ["1m150"]),
        ("1分鐘 +220", 60, 220, ["1m150", "1m200"]),
        ("2分鐘 +300", 120, 300, ["2m"]),
        ("3分鐘 +400", 180, 400, ["3m"]),
        ("2分鐘 +160", 120, 160, ["2m150"]),
        ("3分鐘 +220", 180, 220, ["3m200"]),
        ("5分鐘 +300", 300, 300, ["5m"]),
        ("6分鐘 +350", 360, 350, ["6m"]),
    ]
    for name, secs, chg, expect in cases:
        base = 80000
        pts = [(i * 5, base) for i in range(200)]
        hist, now = mk(pts + [(200 * 5, base + chg)])
        states = {}
        fired = [a["key"] + ("" if d == "up" else "↓")
                 for a, _, _, d in evaluate(hist, base + chg, states, now)]
        good = set(expect).issubset(set(fired))
        ok = ok and good
        print(("  ✅ " if good else "  ❌ ") + name + " → " + str(fired))

    print("\n" + ("✅ 全部測試通過" if ok else "❌ 有測試失敗"))
    return 0 if ok else 1


if __name__ == "__main__":
    argv = sys.argv[1:]
    if "--selftest" in argv:
        sys.exit(selftest())

    def opt(name, default, cast):
        if name in argv:
            i = argv.index(name)
            if i + 1 < len(argv):
                try:
                    return cast(argv[i + 1])
                except Exception:
                    return default
        return default

    sys.exit(run(
        dry_run="--dry-run" in argv,
        loop_seconds=opt("--loop-seconds", None, int),
        state_path=opt("--state", None, str),
        gap=opt("--gap", 360, int),
    ) or 0)
