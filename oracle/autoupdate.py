#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""自動更新：每 5 分鐘從 GitHub 取最新版監控程式，內容有變才換並重啟。
安全機制：語法檢查不過就放棄、舊版備份、只接受含 ALERTS 與 KEEP_SECONDS 的檔案。
"""
import base64
import hashlib
import json
import os
import re
import shutil
import subprocess
import sys
import time
import urllib.request

REPO = "a96009467/btc-price-alert"
PATH = "btc_monitor_live.py"
TARGET = "/opt/btc/btc_monitor_live.py"
BACKUP = "/opt/btc/btc_monitor_live.py.autobak"
LOG = "/opt/btc/autoupdate.log"

API = "https://api.github.com/repos/{}/contents/{}?ref=main".format(REPO, PATH)
RAW = "https://raw.githubusercontent.com/{}/main/{}".format(REPO, PATH)


def log(msg):
    line = "[{}] {}".format(time.strftime("%Y-%m-%d %H:%M:%S"), msg)
    print(line, flush=True)
    try:
        with open(LOG, "a", encoding="utf-8") as f:
            f.write(line + "\n")
    except Exception:
        pass


def _ver(data):
    """從程式內容讀出 VERSION 號，讀不到回 -1"""
    try:
        m = re.search(r"^VERSION\s*=\s*(\d+)", data.decode("utf-8", "replace"), re.M)
        return int(m.group(1)) if m else -1
    except Exception:
        return -1


def _get(url, headers):
    req = urllib.request.Request(url, headers=headers)
    with urllib.request.urlopen(req, timeout=20) as r:
        return r.read()


def fetch():
    # 兩個來源都可能短暫落後（raw 是 CDN 快取、API 偶有延遲），所以都抓，取 VERSION 較新的一份
    cands = []
    try:
        d = _get(RAW + "?v={}".format(int(time.time())),
                 {"User-Agent": "btc-autoupdate/1.1", "Cache-Control": "no-cache"})
        if d and b"ALERTS = [" in d:
            cands.append(("raw", d))
    except Exception as e:
        log("raw 取用失敗: {}".format(e))

    try:
        d = _get(API, {"Accept": "application/vnd.github.raw",
                       "User-Agent": "btc-autoupdate/1.1",
                       "Cache-Control": "no-cache"})
        if d.startswith(b"{"):
            d = base64.b64decode(json.loads(d.decode())["content"])
        if d and b"ALERTS = [" in d:
            cands.append(("api", d))
    except Exception as e:
        log("API 取用失敗: {}".format(e))

    if not cands:
        return None
    if len(cands) == 1:
        log("只有 {} 可用，版本 v{}".format(cands[0][0], _ver(cands[0][1])))
        return cands[0][1]
    best = max(cands, key=lambda c: _ver(c[1]))
    log("來源版本 " + "、".join("{} v{}".format(n, _ver(d)) for n, d in cands)
        + " → 採用 {} v{}".format(best[0], _ver(best[1])))
    return best[1]


def main():
    new = fetch()
    if not new:
        return 0

    text = new.decode("utf-8", "replace")
    if "ALERTS = [" not in text or "KEEP_SECONDS" not in text:
        log("下載內容不像監控程式，放棄")
        return 0

    try:
        cur = open(TARGET, "rb").read()
    except Exception:
        cur = b""

    if hashlib.md5(new).hexdigest() == hashlib.md5(cur).hexdigest():
        print("沒有變更", flush=True)
        return 0

    tmp = "/tmp/btc_monitor_new.py"
    with open(tmp, "wb") as f:
        f.write(new)

    chk = subprocess.run([sys.executable, "-m", "py_compile", tmp],
                         capture_output=True, text=True, cwd="/tmp")
    if chk.returncode != 0:
        log("語法檢查失敗，放棄更新: {}".format(chk.stderr.strip()[:200]))
        return 1

    # 上線前先跑程式自帶的單元測試，測不過就不換（避免邏輯錯誤的版本自動生效）
    try:
        st_test = subprocess.run([sys.executable, tmp, "--selftest"],
                                 capture_output=True, text=True, cwd="/tmp", timeout=120)
        if st_test.returncode != 0:
            log("自測沒通過，放棄更新: {}".format((st_test.stdout or st_test.stderr).strip()[-300:]))
            return 1
        log("自測通過（{}）".format(
            [l for l in st_test.stdout.splitlines() if "全部測試通過" in l][:1] or "ok"))
    except Exception as e:
        log("自測執行異常，放棄更新: {}".format(e))
        return 1

    try:
        shutil.copyfile(TARGET, BACKUP)
    except Exception:
        pass
    shutil.copyfile(tmp, TARGET)
    os.chmod(TARGET, 0o644)

    subprocess.run(["systemctl", "restart", "btc-monitor"], capture_output=True)
    time.sleep(6)
    st = subprocess.run(["systemctl", "is-active", "btc-monitor"],
                        capture_output=True, text=True).stdout.strip()
    log("已更新並重啟，服務狀態={}".format(st))
    if st != "active":
        log("服務沒起來，回滾")
        shutil.copyfile(BACKUP, TARGET)
        subprocess.run(["systemctl", "restart", "btc-monitor"], capture_output=True)
    return 0


if __name__ == "__main__":
    sys.exit(main())
