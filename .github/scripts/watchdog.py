#!/usr/bin/env python3
"""爬蟲看門狗：只在出問題時私訊管理者 Telegram，正常執行什麼都不發。

這支程式只讀 GitHub Actions 的執行結果與紀錄，不含任何爬蟲邏輯。

模式：
  job    爬蟲工作最後一步：看各步驟成敗與執行紀錄（Traceback、讀取失敗、推播失敗、筆數驟降）
  run    爬蟲整次執行結束後（workflow_run）：抓失敗、逾時等整次失敗
  stale  定時檢查：results.json 太久沒更新
  test   手動測試：用假的失敗紀錄跑一次完整流程，真的發一則「測試」警報

防洗版：同一個問題（key）同一天（台灣時間）只提醒一次，狀態存在 Actions cache。
"""
import json
import os
import re
import statistics
import sys
import urllib.parse
import urllib.request
from datetime import datetime, timedelta, timezone
from pathlib import Path

TZ = timezone(timedelta(hours=8))
NOW = datetime.now(TZ)
TODAY = NOW.strftime("%Y-%m-%d")

STATE_FILE = Path(os.environ.get("WATCHDOG_STATE", ".watchdog/state.json"))
LOG_DIR = Path(os.environ.get("WATCHDOG_LOG_DIR", "logs"))
RUN_URL = os.environ.get("RUN_URL", "")
DRY_RUN = os.environ.get("WATCHDOG_DRY_RUN") == "1"  # 本機測試：只印不發

# 步驟 id → (說明, 可能原因)
STEP_LABELS = {
    "core": ("取得私人爬蟲程式失敗", "多半是 CORE_REPO_TOKEN 金鑰過期或被撤銷，請重新產生並更新 secret。"),
    "deps": ("安裝 Python／瀏覽器失敗", "多半是 GitHub 或套件來源暫時連不上，下一輪通常會自己好。"),
    "crawl": ("爬蟲執行失敗", "請看執行紀錄的錯誤訊息。"),
    "push": ("推送 results.json 失敗", "多半是同時有兩次執行在推送而衝突，圖鑑這一輪沒更新。"),
    "notify": ("推播步驟失敗", "Telegram／Discord 這一輪可能沒發出去。"),
    "report": ("每日上新報告失敗", ""),
    "testtg": ("測試推播失敗", ""),
}

# 執行紀錄裡要抓的問題：(key, 說明, 正規式)
LOG_PATTERNS = [
    ("push_fail", "推播發送失敗",
     re.compile(r"發送失敗（已重試|推播失敗|回傳失敗|提醒發送失敗|\[TG免費\] 發送失敗|\[報告\] 發送失敗"
                r"|測試通知發送失敗|測試通知部分失敗|免費頻道測試失敗|\[TG時段\] (讀取訊息|標記已讀|回覆|處理)失敗")),
    ("read_fail", "資料讀取失敗",
     re.compile(r"\[(DB|SEEN)\] 讀取.*失敗|\[yahoo\] (讀取 Yahoo 商店失敗|比價失敗)|DOM 解析失敗"
                r"|\[brandoff\] 第 \d+ 頁讀取失敗|撿漏評分失敗|異常：本次抓取筆數過少|一筆都沒抓到")),
    # 「某來源抓取不完整」的 [WARN] 爬蟲自己會私訊（含恢復通知），這裡不重複
    ("warn", "警告訊息", re.compile(r"\[WARN\](?!.*抓取不完整)")),
]

# 筆數驟降：2nd STREET 每次都完整掃描；資料庫總數含沿用的舊資料，兩者都該穩定
COUNT_KEYS = {"2nd STREET": 0.5, "資料庫總數": 0.8}  # 低於近期中位數的比例就提醒
COUNT_HISTORY = 12
COUNT_MIN_SAMPLES = 4

TS_PREFIX = re.compile(r"^\d{4}-\d\d-\d\dT[\d:.]+Z\s?")
SECRET_PATTERNS = [
    re.compile(r"bot\d+:[A-Za-z0-9_-]{20,}"),
    re.compile(r"https://(?:\w+\.)?discord(?:app)?\.com/api/webhooks/\S+"),
    re.compile(r"gh[pousr]_[A-Za-z0-9]{20,}|github_pat_[A-Za-z0-9_]{20,}"),
]


def redact(text):
    for name in ("TG_BOT_TOKEN", "DC_WEBHOOK_URL", "CORE_REPO_TOKEN", "GITHUB_TOKEN"):
        val = os.environ.get(name)
        if val and len(val) > 6:
            text = text.replace(val, "***")
    for pat in SECRET_PATTERNS:
        text = pat.sub("***", text)
    return text


def short(line, n=140):
    line = redact(TS_PREFIX.sub("", line).strip())
    return line if len(line) <= n else line[: n - 1] + "…"


# ---------- 狀態（防洗版） ----------

def load_state():
    try:
        data = json.loads(STATE_FILE.read_text(encoding="utf-8"))
        return data if isinstance(data, dict) else {}
    except Exception:
        return {}


def save_state(state):
    STATE_FILE.parent.mkdir(parents=True, exist_ok=True)
    state["alerted"] = {k: d for k, d in (state.get("alerted") or {}).items() if d == TODAY}
    STATE_FILE.write_text(json.dumps(state, ensure_ascii=False, indent=1), encoding="utf-8")


def already_alerted(state, key):
    return (state.get("alerted") or {}).get(key) == TODAY


def mark(state, key):
    state.setdefault("alerted", {})[key] = TODAY


# ---------- Telegram ----------

def send_alert(problems, title="⚠️ 2nd STREET 爬蟲警報", footer="同一問題今天不再重複提醒。"):
    lines = [title, ""]
    for label, detail in problems:
        lines.append(f"• {label}" + (f"：{detail}" if detail else ""))
    if RUN_URL:
        lines += ["", f"執行紀錄：{RUN_URL}"]
    if footer:
        lines += ["", footer]
    text = redact("\n".join(lines))[:3900]
    print("---- 警報內容 ----\n" + text + "\n------------------")

    token, chat = os.environ.get("TG_BOT_TOKEN"), os.environ.get("TG_ADMIN_CHAT_ID")
    if DRY_RUN:
        print("[看門狗] 本機測試模式，不實際發送。")
        return True
    if not token or not chat:
        print("::warning::未設定 TG_BOT_TOKEN 或 TG_ADMIN_CHAT_ID，警報只記在執行紀錄。")
        return False
    data = urllib.parse.urlencode({"chat_id": chat, "text": text, "disable_web_page_preview": "true"}).encode()
    for attempt in range(3):
        try:
            req = urllib.request.Request(f"https://api.telegram.org/bot{token}/sendMessage", data=data, method="POST")
            with urllib.request.urlopen(req, timeout=15) as resp:
                if json.loads(resp.read().decode()).get("ok"):
                    print("[看門狗] 已私訊管理者。")
                    return True
        except Exception as e:  # 錯誤訊息不含 token；保險起見仍遮蔽
            print(f"[看門狗] 發送失敗（第 {attempt + 1}/3 次）：{redact(str(e))}")
    print("::warning::看門狗警報發送失敗，下一輪會再試。")
    return False


def write_summary(problems):
    path = os.environ.get("GITHUB_STEP_SUMMARY")
    if not path:
        return
    with open(path, "a", encoding="utf-8") as f:
        f.write("### 看門狗\n\n")
        if problems:
            f.write("\n".join(f"- {label}：{detail}" for label, detail in problems) + "\n")
        else:
            f.write("- 沒有發現問題\n")


def report(state, found):
    """found: [(key, label, detail)]；今天已提醒過的略過，其餘合成一則私訊。"""
    write_summary([(label, detail) for _, label, detail in found])
    fresh = [(k, label, detail) for k, label, detail in found if not already_alerted(state, k)]
    for k, label, _ in found:
        if already_alerted(state, k):
            print(f"[看門狗] {label}：今天已提醒過，略過。")
    if not fresh:
        if not found:
            print("[看門狗] 沒有發現問題。")
        return
    if send_alert([(label, detail) for _, label, detail in fresh]):
        for k, _, _ in fresh:
            mark(state, k)


# ---------- job：爬蟲工作最後一步 ----------

def read_logs():
    lines = []
    if LOG_DIR.is_dir():
        for p in sorted(LOG_DIR.glob("*.log")):
            lines += p.read_text(encoding="utf-8", errors="replace").splitlines()
    return lines


def scan_log(lines):
    found = []
    # Traceback：取例外那一行
    tb = []
    for i, line in enumerate(lines):
        if "Traceback (most recent call last)" in line:
            for nxt in lines[i + 1:i + 80]:
                s = TS_PREFIX.sub("", nxt)
                if s and not s.startswith((" ", "\t")):
                    tb.append(short(s))
                    break
    if tb:
        found.append(("traceback", "程式出現錯誤（Traceback）", f"{len(tb)} 次，例如 {tb[-1]}"))
    for key, label, pat in LOG_PATTERNS:
        hits = [line for line in lines if pat.search(line)]
        if hits:
            found.append((key, label, f"{len(hits)} 筆，例如 {short(hits[-1])}"))
    return found


def parse_counts(lines):
    for line in reversed(lines):
        if "[SUMMARY] 本次抓到：" in line:
            body = line.split("本次抓到：", 1)[1]
            part, _, rest = body.partition("；")
            counts = {name.strip(): int(n) for name, n in re.findall(r"([^、]+?) (\d+) 件", part)}
            m = re.search(r"資料庫共 (\d+) 件", rest)
            if m:
                counts["資料庫總數"] = int(m.group(1))
            return counts
    return {}


def check_counts(state, counts):
    found = []
    hist = state.setdefault("counts", {})
    for key, ratio in COUNT_KEYS.items():
        val = counts.get(key)
        if val is None or val == 0:  # 0 件爬蟲自己會私訊
            continue
        past = hist.get(key) or []
        if len(past) >= COUNT_MIN_SAMPLES:
            med = statistics.median(past)
            if val < med * ratio:
                found.append((f"count_{key}", f"{key} 筆數驟降", f"本次 {val} 件，近期一般約 {med:.0f} 件"))
        hist[key] = (past + [val])[-COUNT_HISTORY:]
    return found


def mode_job(state, steps, lines):
    found = []
    failed_steps = [sid for sid, info in steps.items() if (info or {}).get("outcome") == "failure" and sid in STEP_LABELS]
    for sid in failed_steps:
        label, hint = STEP_LABELS[sid]
        found.append((f"step_{sid}", label, hint))
    if os.environ.get("JOB_STATUS") == "cancelled" and (steps.get("crawl") or {}).get("outcome") == "cancelled":
        found.append(("timeout", "爬蟲執行逾時或被中止", "超過 20 分鐘仍未跑完，這一輪資料沒有更新。"))
    found += scan_log(lines)
    found += check_counts(state, parse_counts(lines))
    report(state, found)
    # 整次執行的失敗已在這裡說清楚（或今天提醒過）：workflow_run 那邊就不再重複發
    if any(already_alerted(state, k) for k, _, _ in found if k.startswith("step_") or k == "timeout"):
        mark(state, "run_failed")


# ---------- run：整次執行失敗（含逾時） ----------

def gh_api(path):
    req = urllib.request.Request(
        f"https://api.github.com/repos/{os.environ['GITHUB_REPOSITORY']}/{path}",
        headers={"Authorization": f"Bearer {os.environ['GITHUB_TOKEN']}",
                 "Accept": "application/vnd.github+json"})
    with urllib.request.urlopen(req, timeout=20) as resp:
        return json.loads(resp.read().decode())


def _dt(s):
    return datetime.fromisoformat(s.replace("Z", "+00:00")) if s else None


def mode_run(state):
    conclusion = os.environ.get("RUN_CONCLUSION", "")
    run_id = os.environ.get("RUN_ID", "")
    jobs = gh_api(f"actions/runs/{run_id}/jobs").get("jobs", []) if run_id else []
    # 排隊中被較新一輪取代的執行會是 cancelled 且從沒開始，不算問題；真正跑到逾時才算
    ran_long = any(
        _dt(j.get("started_at")) and _dt(j.get("completed_at"))
        and _dt(j["completed_at"]) - _dt(j["started_at"]) >= timedelta(minutes=19)
        for j in jobs)
    timed_out = any(j.get("conclusion") == "timed_out" for j in jobs)
    if conclusion in ("failure", "timed_out", "startup_failure") or timed_out or (conclusion == "cancelled" and ran_long):
        if already_alerted(state, "run_failed"):
            print("[看門狗] 這次失敗已由爬蟲工作內的檢查提醒過（或今天已提醒），略過。")
            return
        failed = [s.get("name") for j in jobs for s in (j.get("steps") or []) if s.get("conclusion") in ("failure", "timed_out", "cancelled")]
        detail = ("逾時（超過 20 分鐘）" if (timed_out or ran_long or conclusion == "timed_out") else f"結果：{conclusion}")
        if failed:
            detail += f"，停在「{failed[0]}」"
        report(state, [("run_failed", "爬蟲排程執行失敗", detail)])
    else:
        print(f"[看門狗] 執行結果 {conclusion or '未知'}，不需提醒。")


# ---------- stale：資料太久沒更新 ----------

def mode_stale(state):
    max_hours = float(os.environ.get("STALE_HOURS", "3"))
    try:
        updated = json.loads(Path("results.json").read_text(encoding="utf-8")).get("updated", "")
        dt = datetime.strptime(updated[:19], "%Y-%m-%d %H:%M:%S").replace(tzinfo=TZ)
    except Exception as e:
        report(state, [("stale", "讀不到 results.json 的更新時間", short(str(e)))])
        return
    age = NOW - dt
    print(f"[看門狗] results.json 最後更新 {updated}（{age.total_seconds() / 3600:.1f} 小時前）")
    if age > timedelta(hours=max_hours):
        when = "今天還沒更新過" if dt.strftime("%Y-%m-%d") != TODAY else f"已經 {age.total_seconds() / 3600:.1f} 小時沒更新"
        report(state, [("stale", "圖鑑資料太久沒更新", f"{when}（最後更新 {updated}），排程可能沒有在跑。")])
    else:
        report(state, [])


# ---------- test：模擬失敗 ----------

def mode_test():
    fake_steps = {"core": {"outcome": "failure"}, "crawl": {"outcome": "skipped"}}
    fake_log = [
        "[TG/2ndstreet] 發送失敗（已重試 3 次）: HTTP Error 429: Too Many Requests",
        "Traceback (most recent call last):",
        '  File "crawler.py", line 1, in <module>',
        "KeyError: 'price'",
        "[SUMMARY] 本次抓到：2nd STREET 120 件、ECO 30 件、BRAND OFF 60 件；資料庫共 2900 件",
    ]
    state = {"counts": {"2nd STREET": [1100, 1180, 1150, 1200]}}  # 假的近期筆數，讓驟降判斷會觸發
    found = []
    for sid, info in fake_steps.items():
        if info["outcome"] == "failure":
            found.append(STEP_LABELS[sid])
    found += [(label, detail) for _, label, detail in scan_log(fake_log)]
    found += [(label, detail) for _, label, detail in check_counts(state, parse_counts(fake_log))]
    ok = send_alert(found, title="🧪【測試】2nd STREET 爬蟲警報（模擬，不是真的出錯）",
                    footer="收到這則代表看門狗能正常私訊你。真的出錯時會長這樣。")
    write_summary(found)
    if not ok and not DRY_RUN:
        sys.exit("測試警報沒有送出，請檢查 TG_BOT_TOKEN 與 TG_ADMIN_CHAT_ID。")


def main():
    mode = sys.argv[1] if len(sys.argv) > 1 else "job"
    if mode == "test":
        mode_test()
        return
    state = load_state()
    try:
        if mode == "job":
            steps = json.loads(os.environ.get("STEPS_JSON") or "{}")
            mode_job(state, steps, read_logs())
        elif mode == "run":
            mode_run(state)
        elif mode == "stale":
            mode_stale(state)
        else:
            sys.exit(f"未知模式：{mode}")
    finally:
        save_state(state)


if __name__ == "__main__":
    main()
