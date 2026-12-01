"""
2nd STREET 台灣 + Eco Ring 台灣 包包 新上架 多站點爬蟲
功能：
  1. 2nd STREET 維持原有精準抓取與去重／推播流程
  2. Eco Ring 專注唯一包包入口：https://shop.eco-ring.com.tw/catalogue?tab=bargain-sale&type=bag&category=bag
     - 首次執行：自動全掃全部頁數（建立完整資料庫）
     - 常態執行：僅掃描第 1 ~ 3 頁
  3. 精準萃取商品單品連結，避免誤抓品牌頁或全商品目錄頁
  4. 金額介於 MIN_PRICE（300 元）與 MAX_PRICE（100,000 元）之間，並強化包款與 18 大品牌精準篩選
  5. 支援 --no-notify 與 --notify-only 分段執行，先完成 git push 再發送 Telegram 推播
  6. 支援歷史上架時間（first_seen）24 小時熱點統計（--analyze、--rebuild-stats 與自動寫入 results.json）
  7. 頁面載入改用 domcontentloaded + 等待商品元素，並自動重試；單一來源失敗時保留該來源舊資料，
     避免誤判下架、之後又被當成新上架而重複推播
"""
import hashlib
import html
import json
import os
import re
import sys
import time
import traceback
import urllib.parse
import urllib.request
from datetime import datetime, timedelta, timezone
from pathlib import Path
from urllib.parse import urljoin

from playwright.sync_api import sync_playwright

# ==================== 1. 設定區 ====================
BASE = "https://store.2ndstreet.com.tw"
ECORING_BASE = "https://shop.eco-ring.com.tw"
CATALOG_URL = "https://playhere888-cat.github.io/2ndstreet-tracker/"

ENABLE_2NDSTREET = True
ENABLE_ECORING = True

CATEGORY_URLS = {
    "new":  "https://store.2ndstreet.com.tw/v2/official/SalePageCategory/442464",
    "sale": "https://store.2ndstreet.com.tw/v2/official/SalePageCategory/442514",
}
PAGE_PARAM = "page"
MAX_PAGES = 1

# Eco Ring 專注包包入口（已刪除 sale 折扣頁）
ECORING_URLS = {
    "bag": "https://shop.eco-ring.com.tw/catalogue?tab=bargain-sale&type=bag&category=bag",
}
ECORING_INITIAL_MAX_PAGES = 50  # 首次全掃上限（遇到無商品或重複頁會提前自動停止）
ECORING_STEADY_MAX_PAGES = 3    # 有基準資料後，日常排程僅掃第 1 ~ 3 頁

SEL_ITEM = "a[href*='/SalePage/']"
ID_REGEX = r"/SalePage/(?:Index/)?(\d+)"

MIN_PRICE = 300     # 排除型號/編號/折扣數字誤判
MAX_PRICE = 100000  # 超過此金額不掃入

BAG_ONLY = True
BAG_WORDS = (
    "包", "袋", "BAG", "TOTE", "POUCH", "BACKPACK", "CROSSBODY", "SHOULDER",
    "HAND", "CLUTCH", "BOSTON", "HOBO", "BUCKET", "MINI", "VANITY",
    "斜背包", "手提包", "側背包", "托特包", "水桶包", "後背包", "肩背包", "腰包", "戴妃包"
)
NOT_BAG_WORDS = (
    "錢包", "皮夾", "長夾", "短夾", "中夾", "零錢包", "卡夾", "卡包", "名片夾", "鑰匙圈", "鑰匙包",
    "名片包", "卡片包", "卡片夾", "卡套", "證件套", "零錢袋",
    "包鞋", "包頭鞋", "涼鞋", "拖鞋", "漁夫帽", "帽子", "鴨舌帽", "吊飾", "掛飾",
    "絲巾", "圍巾", "太陽眼鏡", "墨鏡", "腰帶", "皮帶", "飾品", "耳環", "項鍊", "戒指", "手鍊",
    "WALLET", "CARD HOLDER", "CARDHOLDER", "CARD CASE", "COIN PURSE", "COIN CASE", "KEY", "SCARF", "HAT", "CAP", "SUNGLASSES", "BELT", "CHARM", "SHOES", "SANDAL"
)

TARGET_BRANDS_RAW = [
    "Christian Dior", "BOTTEGA VENETA", "FENDI", "Salvatore Ferragamo",
    "LOEWE", "BURBERRY", "Chloe", "HERMES", "BALENCIAGA", "SAINT LAURENT",
    "MIU MIU", "YVES SAINT LAURENT", "BURBERRY LONDON", "LOUIS VUITTON",
    "GUCCI", "CHANEL", "CELINE", "PRADA",
]

BRAND_ALIASES = {
    "DIOR": "CHRISTIAN DIOR",
    "LV": "LOUIS VUITTON",
    "YSL": "SAINT LAURENT",
    "BV": "BOTTEGA VENETA",
    "思琳": "CELINE",
}

SOLD_RE = re.compile(r"售完|售罄|缺貨|補貨中|SOLD\s*OUT|已售出(?!\s*[\d,]+)", re.I)
USD_TO_TWD = 32.5
TZ_TAIPEI = timezone(timedelta(hours=8))
TIME_FMT = "%Y-%m-%d %H:%M:%S"

ACTIVE_START_HOUR = 8   # 台灣時間 08:00
ACTIVE_END_HOUR = 20    # 台灣時間 20:00

DATA_FILE = Path("results.json")
PENDING_NOTIFY_FILE = Path("pending_notify.json")
NEW_DAYS = 3
MIN_KEEP_RATIO = 0.05
MAX_NOTIFY_ITEMS = 8
NOTIFY_ON_FIRST_RUN = False

GOTO_RETRIES = 3          # 頁面載入失敗時的重試次數
GOTO_TIMEOUT_MS = 45000   # 單次載入逾時
WAIT_ITEM_MS = 30000      # 載入後等待商品元素出現的時間
# ==================================================


def normalize_text(raw):
    return re.sub(r"\s+", " ", str(raw or "")).strip().upper()


TARGET_BRANDS = {
    normalize_text(b) for b in (TARGET_BRANDS_RAW or []) if normalize_text(b)
}


def is_within_active_hours(now_dt=None):
    dt = now_dt or datetime.now(timezone.utc).astimezone(TZ_TAIPEI)
    current_minutes = dt.hour * 60 + dt.minute
    return (ACTIVE_START_HOUR * 60) <= current_minutes <= (ACTIVE_END_HOUR * 60)


def parse_to_taipei_dt(raw_time):
    if not raw_time:
        return None
    s = str(raw_time).strip()
    try:
        dt = datetime.fromisoformat(s)
        if dt.tzinfo is None:
            dt = dt.replace(tzinfo=TZ_TAIPEI)
        return dt.astimezone(TZ_TAIPEI)
    except Exception:
        pass
    for fmt in (TIME_FMT, "%Y/%m/%d %H:%M:%S", "%Y-%m-%dT%H:%M:%S"):
        try:
            return datetime.strptime(s, fmt).replace(tzinfo=TZ_TAIPEI)
        except Exception:
            continue
    return None


def format_taipei_str(raw_time):
    dt = parse_to_taipei_dt(raw_time)
    if dt:
        return dt.strftime(TIME_FMT)
    return str(raw_time or "").replace("T", " ").split("+")[0].strip()


def category_of(name):
    head = (name or "").split("//")[0]
    parts = [p.strip() for p in head.split("/") if p.strip()]
    return parts[-1] if len(parts) >= 2 else head


def _expand_brand_candidates(text):
    upper = normalize_text(text)
    expanded = [upper]
    for alias, canonical in BRAND_ALIASES.items():
        a = normalize_text(alias)
        if re.fullmatch(r"[A-Z0-9 ]+", a):
            # 英文縮寫必須是完整單字（避免 LV 誤中 CALVIN、BV 誤中 BVLGARI）
            hit = re.search(rf"(?<![A-Z0-9]){re.escape(a)}(?![A-Z0-9])", upper)
        else:
            hit = a in upper   # 中文別名（例如 思琳）用一般包含比對
        if hit:
            expanded.append(canonical)
    return " ".join(expanded)


def brand_of(name):
    raw = str(name or "").strip()
    head = raw.split("//")[0]
    parts = [p.strip() for p in head.split("/") if p.strip()]
    candidate = re.sub(r"^【[^】]*】\s*", "", parts[0]) if parts else raw
    upper_raw = _expand_brand_candidates(raw)
    upper_cand = normalize_text(candidate)

    for b in sorted(TARGET_BRANDS, key=len, reverse=True):
        if b == upper_cand or re.search(rf"(?<![A-Z0-9]){re.escape(b)}(?![A-Z0-9])", upper_raw):
            return b
    return upper_cand or "其他"


def is_target_brand(name):
    if not TARGET_BRANDS:
        return True
    upper_name = _expand_brand_candidates(name)
    if brand_of(name) in TARGET_BRANDS:
        return True
    return any(
        re.search(rf"(?<![A-Z0-9]){re.escape(b)}(?![A-Z0-9])", upper_name)
        for b in TARGET_BRANDS
    )


def _has_word(word, text_upper):
    """英文字詞用「完整單字」比對（避免 CAP 誤中 CAPUCINES、KEY 誤中 MONKEY）；中文用一般包含"""
    w = normalize_text(word)
    if re.fullmatch(r"[A-Z0-9 ]+", w):
        return bool(re.search(rf"(?<![A-Z0-9]){re.escape(w)}(?![A-Z0-9])", text_upper))
    return w in text_upper


def is_bag(name):
    cat = normalize_text(category_of(name))
    full_upper = normalize_text(name)
    if any(_has_word(w, cat) or _has_word(w, full_upper) for w in NOT_BAG_WORDS):
        return False
    return any(normalize_text(w) in cat or normalize_text(w) in full_upper for w in BAG_WORDS)


def is_within_price_limit(item):
    try:
        price = int(item.get("price") or 0)
    except (ValueError, TypeError):
        return False
    return MIN_PRICE <= price <= MAX_PRICE


def clean_url(url):
    if not url:
        return ""
    if url.count("https://") > 1:
        url = "https://" + url.split("https://")[-1]
    return url


def safe_goto(page, url, wait_selector=None):
    """載入頁面：不等 networkidle（這類網站背景請求不斷，永遠等不到），失敗會自動重試"""
    for attempt in range(1, GOTO_RETRIES + 1):
        try:
            page.goto(url, wait_until="domcontentloaded", timeout=GOTO_TIMEOUT_MS)
            if wait_selector:
                try:
                    page.wait_for_selector(wait_selector, state="attached", timeout=WAIT_ITEM_MS)
                except Exception:
                    print("  等待商品元素逾時，仍嘗試繼續解析")
            return True
        except Exception as e:
            print(f"  [goto] 第 {attempt}/{GOTO_RETRIES} 次載入失敗：{str(e)[:90]}")
            time.sleep(3 * attempt)
    print(f"  [goto] 放棄此頁：{url}")
    return False


def scroll_to_bottom(page):
    last, still = -1, 0
    start = time.time()
    for _ in range(80):
        if time.time() - start > 240:
            break
        page.mouse.wheel(0, 5000)
        time.sleep(1.0)
        n = page.locator(SEL_ITEM).count()
        if n == last:
            still += 1
            if still >= 4:
                break
        else:
            still = 0
        last = n


JS_CARDS = r"""
(sel) => {
  const out = [];
  document.querySelectorAll(sel).forEach((a) => {
    let card = a;
    for (let i = 0; i < 6 && card && !/\$|NT|[\d,]{3,}/.test(card.innerText || ""); i++) {
      card = card.parentElement;
    }
    if (!card) return;
    const imgs = Array.from(card.querySelectorAll("img")).filter(
      (i) => !/ProductBadge|badge/i.test((i.src || "") + (i.alt || "") + (i.getAttribute("data-qe-id") || ""))
    );
    const img = imgs[0] || null;
    const soldEl = card.querySelector(
      '[class*="soldout" i], [class*="sold-out" i], [class*="sold_out" i], [class*="out-of-stock" i], [class*="outofstock" i]'
    );
    const strikeTexts = Array.from(card.querySelectorAll("del, s, strike, [class*='line-through' i], [style*='line-through' i]"))
      .map((el) => (el.innerText || "").trim())
      .filter(Boolean);
    out.push({
      sold: !!soldEl,
      href: a.getAttribute("href") || "",
      text: card.innerText || "",
      strikeText: strikeTexts.join(" "),
      img: img ? (img.currentSrc || img.src || img.getAttribute("data-src") || "") : "",
      alt: img ? (img.alt || "") : "",
    });
  });
  return out;
}
"""

JS_ECORING_CARDS = r"""
() => {
  const out = [];
  const seenCardKey = new Set();

  const isNonProductHref = (h) => {
    if (!h) return true;
    const lower = h.toLowerCase();
    return (
      lower === "/" ||
      lower.includes("/brand/") ||
      lower.includes("/catalogue") ||
      lower.includes("/product-category/") ||
      lower.includes("/wishlist") ||
      lower.includes("/cart") ||
      lower.includes("/profile") ||
      lower.includes("google.com/maps") ||
      lower.startsWith("#") ||
      lower.startsWith("javascript:")
    );
  };

  const findProductHref = (card) => {
    if (card.tagName === "A") {
      const h = card.getAttribute("href") || "";
      if (!isNonProductHref(h)) return h;
    }
    const links = Array.from(card.querySelectorAll("a[href]"));
    const preferred = links.find((a) => {
      const h = a.getAttribute("href") || "";
      return !isNonProductHref(h) && /\/(?:product|item|shop|luxr)\//i.test(h);
    });
    if (preferred) return preferred.getAttribute("href") || "";
    const fallback = links.find((a) => !isNonProductHref(a.getAttribute("href") || ""));
    return fallback ? (fallback.getAttribute("href") || "") : "";
  };

  const candidates = Array.from(document.querySelectorAll("a[href], article, li, div")).filter((el) => {
    if (el.closest("header, nav, footer")) return false;
    const txt = (el.innerText || "").trim();
    if (!txt || txt.length < 6 || txt.length > 500) return false;
    const hasPrice = /(?:NT\$|\$|TWD)\s*[\d,]+|\b\d{1,3}(?:,\d{3})+\b/i.test(txt);
    if (!hasPrice) return false;
    const imgs = Array.from(el.querySelectorAll("img")).filter(
      (i) => !/logo|icon|badge|banner|svg|line/i.test((i.src || "") + (i.alt || "") + (i.className || ""))
    );
    return imgs.length > 0;
  });

  for (const el of candidates) {
    let card = el;
    for (let i = 0; i < 3 && card && card.parentElement; i++) {
      const pTxt = (card.parentElement.innerText || "").trim();
      const priceMatches = pTxt.match(/(?:NT\$|\$|TWD)\s*[\d,]+|\b\d{1,3}(?:,\d{3})+\b/gi) || [];
      if (priceMatches.length === 1 && pTxt.length <= 500) {
        card = card.parentElement;
      } else {
        break;
      }
    }

    const txt = (card.innerText || "").trim();
    if (!txt || txt.length > 500) continue;

    const imgs = Array.from(card.querySelectorAll("img")).filter(
      (i) => !/logo|icon|badge|banner|svg|line/i.test((i.src || "") + (i.alt || "") + (i.className || ""))
    );
    const img = imgs[0] || null;
    const imgSrc = img
      ? (img.currentSrc || img.src || img.getAttribute("data-src") || img.getAttribute("data-lazy-src") || "")
      : "";

    const href = findProductHref(card);
    const key = `${href}|${txt.slice(0, 90)}`;
    if (seenCardKey.has(key)) continue;
    seenCardKey.add(key);

    const strikeTexts = Array.from(card.querySelectorAll("del, s, strike, [class*='line-through' i], [style*='line-through' i]"))
      .map((sEl) => (sEl.innerText || "").trim())
      .filter(Boolean);

    out.push({
      sold: false,
      href,
      text: txt,
      strikeText: strikeTexts.join(" "),
      img: imgSrc,
      alt: img ? (img.alt || "") : "",
    });
  }

  return out;
}
"""


def _extract_prices_from_json(obj, found):
    if isinstance(obj, dict):
        pid = obj.get("salePageId") or obj.get("SalePageId") or obj.get("productId") or obj.get("ProductId")
        raw_price = None
        raw_orig = None
        for k in ("price", "Price", "salePrice", "SalePrice", "finalPrice", "FinalPrice", "twdPrice"):
            if k in obj and obj[k] is not None:
                raw_price = obj[k]
                break
        for k in ("suggestedPrice", "SuggestedPrice", "listPrice", "ListPrice", "originPrice"):
            if k in obj and obj[k] is not None:
                raw_orig = obj[k]
                break

        if pid is not None and raw_price is not None:
            try:
                p_val = float(str(raw_price).replace(",", ""))
                if p_val >= MIN_PRICE and "." not in str(raw_price):
                    p_int = int(round(p_val))
                    o_int = None
                    if raw_orig is not None:
                        o_val = float(str(raw_orig).replace(",", ""))
                        if o_val > p_int and "." not in str(raw_orig):
                            o_int = int(round(o_val))
                    found[str(pid)] = {"price": p_int, "orig_price": o_int}
            except ValueError:
                pass

        for v in obj.values():
            _extract_prices_from_json(v, found)
    elif isinstance(obj, list):
        for item in obj:
            _extract_prices_from_json(item, found)


def _extract_num_list(text, is_us, has_decimal):
    raw_text = text or ""
    curr_matches = re.findall(
        r"(?:US\$|NT\$|TWD|USD|JPY|¥|\$)\s*([\d,]+(?:\.\d+)?)",
        raw_text,
        flags=re.I,
    )
    vals = []
    for m in curr_matches:
        try:
            v = float(m.replace(",", ""))
            if v > 0:
                vals.append(v)
        except ValueError:
            continue

    if not vals:
        comma_matches = re.findall(r"\b(\d{1,3}(?:,\d{3})+(?:\.\d+)?)\b", raw_text)
        for m in comma_matches:
            try:
                v = float(m.replace(",", ""))
                if v > 0:
                    vals.append(v)
            except ValueError:
                continue

    if not vals:
        return []

    if is_us or has_decimal:
        converted = [round(v * USD_TO_TWD) for v in vals]
    else:
        converted = [round(v) for v in vals]   # 修正：原本只保留最後一個數字

    return [x for x in converted if x >= MIN_PRICE]


def parse_card(raw):
    text = raw.get("text") or ""
    if len(text) > 900:
        return None

    is_us = bool(re.search(r"\bUS\$|\bUSD\b", text, flags=re.I))
    has_decimal = bool(re.search(r"\d[\d,]*\.\d+", text))
    amounts = _extract_num_list(text, is_us, has_decimal)

    if not amounts:
        for l in text.splitlines():
            l = l.strip()
            if re.fullmatch(r"\d{1,3}(?:,\d{3})+", l):
                val = int(l.replace(",", ""))
                conv = round(val * USD_TO_TWD) if is_us else val
                if conv >= MIN_PRICE:
                    amounts.append(conv)

    if not amounts:
        return None

    price = min(amounts)
    orig = max(amounts) if max(amounts) > price else None

    strike_amounts = _extract_num_list(raw.get("strikeText", ""), is_us, has_decimal)
    if strike_amounts:
        max_strike = max(strike_amounts)
        if max_strike > price:
            orig = max_strike

    lines = [l.strip() for l in text.splitlines() if l.strip()]
    names = [
        l for l in lines
        if not re.search(r"\$|NT|USD|TWD|JPY|¥|折|加入購物袋|^[\d,\.]+$", l, flags=re.I)
    ]
    name = max(names, key=len) if names else (raw.get("alt") or "")
    return {"name": name or raw.get("alt", ""), "price": price, "orig_price": orig}


def _normalize_source_key(raw_source):
    s = str(raw_source or "").strip().lower()
    if s in ("eco", "ecoring", "eco-ring"):
        return "eco"
    return "2ndstreet"


def _source_label(item):
    if _normalize_source_key(item.get("source")) == "eco":
        return "ECO"
    return "2ND STREET"


def _filter_and_add_items(target_items, raw_list, source, category):
    src_key = _normalize_source_key(source)
    id_prefix = "eco" if src_key == "eco" else "2nd"
    src_tag = "ECO" if src_key == "eco" else "2ND STREET"

    got = []
    for it in raw_list:
        if not it.get("id"):
            continue
        prefixed_id = f"{id_prefix}_{it['id']}"
        got.append({
            **it,
            "id": prefixed_id,
            "source": src_key,
            "source_label": src_tag,
            "category": category,
        })

    total = len(got)
    got = [i for i in got if is_within_price_limit(i)]

    if BAG_ONLY:
        got = [i for i in got if is_bag(i["name"])]
    if TARGET_BRANDS:
        got = [i for i in got if is_target_brand(i["name"])]

    sold_n = sum(1 for i in got if i["sold"])
    if not (got and sold_n / len(got) > 0.6):
        got = [i for i in got if not i["sold"]]

    print(f"[{src_key}/{category}] 原始 {total} 件 -> 篩選後（NT${MIN_PRICE:,}~NT${MAX_PRICE:,}） {len(got)} 件")
    for it in got:
        if it["id"] in target_items:
            existing = target_items[it["id"]]
            existing["tags"].add(category)
            if it.get("url") and not re.search(r"/(?:catalogue|product-category)(?:[/?#]|$)", it["url"], flags=re.I):
                existing["url"] = it["url"]
            if it["orig_price"]:
                existing.update(price=it["price"], orig_price=it["orig_price"])
            if it.get("img") and not existing.get("img"):
                existing["img"] = it["img"]
        else:
            it["tags"] = {category}
            target_items[it["id"]] = it
    return got


def extract_2ndstreet_items(page, category, api_price_map=None):
    out = {}
    api_price_map = api_price_map or {}
    for raw in page.evaluate(JS_CARDS, SEL_ITEM):
        m = re.search(ID_REGEX, raw.get("href") or "")
        if not m:
            continue
        pid = m.group(1)
        info = parse_card(raw)

        api_info = api_price_map.get(pid)
        if api_info and api_info.get("price") and int(api_info["price"]) >= MIN_PRICE:
            price = int(api_info["price"])
            orig_price = api_info.get("orig_price")
            name = info.get("name") if info and info.get("name") else (raw.get("alt") or "")
        else:
            if not info:
                continue
            price = info.get("price")
            orig_price = info.get("orig_price")
            name = info.get("name") or ""

        if not name or not price or int(price) < MIN_PRICE:
            continue

        img_clean = clean_url(urljoin(BASE, raw.get("img") or "")) if raw.get("img") else ""
        url_clean = clean_url(urljoin(BASE, raw.get("href") or ""))

        out[pid] = {
            "sold": bool(raw.get("sold")) or bool(SOLD_RE.search(raw.get("text") or "")),
            "id": pid,
            "name": name,
            "price": int(price),
            "orig_price": orig_price,
            "url": url_clean,
            "img": img_clean,
        }
    return list(out.values())


def _eco_stable_key(name, price):
    norm_name = re.sub(r"\s+", "", str(name or "").strip().lower())
    raw_key = f"{norm_name}|{int(price)}"
    return hashlib.md5(raw_key.encode("utf-8")).hexdigest()[:12]


def extract_ecoring_items(page, fallback_url):
    out = {}
    for raw in page.evaluate(JS_ECORING_CARDS):
        href = str(raw.get("href") or "").strip()
        info = parse_card(raw)
        if not info:
            continue

        name = str(info.get("name") or raw.get("alt") or "").strip()
        price = info.get("price")
        if not name or not price or int(price) < MIN_PRICE:
            continue

        url_clean = clean_url(urljoin(ECORING_BASE, href)) if href else fallback_url
        img_clean = clean_url(urljoin(ECORING_BASE, raw.get("img") or "")) if raw.get("img") else ""

        pid = _eco_stable_key(name, int(price))
        if pid not in out:
            out[pid] = {
                "sold": bool(raw.get("sold")) or bool(SOLD_RE.search(raw.get("text") or "")),
                "id": pid,
                "name": name,
                "price": int(price),
                "orig_price": info.get("orig_price"),
                "url": url_clean,
                "img": img_clean,
            }
    return list(out.values())


def _scroll_simple(page):
    last, still = -1, 0
    start = time.time()
    for _ in range(18):
        if time.time() - start > 35:
            break
        page.mouse.wheel(0, 4500)
        time.sleep(0.7)
        n = page.locator("a[href], img").count()
        if n == last:
            still += 1
            if still >= 2:
                break
        else:
            still = 0
        last = n


def _try_click_ecoring_more(page):
    try:
        btn = page.locator("button:has-text('下一頁'), a:has-text('下一頁'), button:has-text('載入更多'), button:has-text('看更多')").first
        if btn.is_visible(timeout=1000):
            btn.click()
            page.wait_for_timeout(1500)
            return True
    except Exception:
        pass
    return False


def _has_eco_baseline(prev_items):
    return any(_normalize_source_key(v.get("source")) == "eco" for v in (prev_items or {}).values())


def crawl(debug=False, eco_initial_full_scan=True):
    """回傳 (items, failed_sources)；failed_sources 是本次抓取不完整的來源，之後會保留其舊資料"""
    items = {}
    failed_sources = set()
    eco_max_pages = ECORING_INITIAL_MAX_PAGES if eco_initial_full_scan else ECORING_STEADY_MAX_PAGES

    with sync_playwright() as p:
        browser = p.chromium.launch(headless=True)
        ctx = browser.new_context(
            locale="zh-TW",
            timezone_id="Asia/Taipei",
            geolocation={"latitude": 25.0330, "longitude": 121.5654},
            permissions=["geolocation"],
            extra_http_headers={"Accept-Language": "zh-TW,zh;q=0.9,en-US;q=0.8,en;q=0.7"},
            user_agent="Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/124.0 Safari/537.36",
        )
        page = ctx.new_page()
        api_price_map = {}

        def _on_response(r):
            try:
                ct = r.headers.get("content-type") or ""
                if "json" in ct:
                    _extract_prices_from_json(r.json(), api_price_map)
            except Exception:
                pass

        page.on("response", _on_response)

        if ENABLE_2NDSTREET:
            for cat, url in CATEGORY_URLS.items():
                url = clean_url(url)
                for pg in range(1, MAX_PAGES + 1):
                    try:
                        sep = "&" if "?" in url else "?"
                        if not safe_goto(page, f"{url}{sep}{PAGE_PARAM}={pg}", wait_selector=SEL_ITEM):
                            failed_sources.add("2ndstreet")
                            break
                        scroll_to_bottom(page)
                        raw_2nd = extract_2ndstreet_items(page, cat, api_price_map=api_price_map)
                        if not raw_2nd:
                            print(f"[2ndstreet/{cat}] 頁面沒有解析到任何商品，視為本次抓取失敗。")
                            failed_sources.add("2ndstreet")
                            break
                        got = _filter_and_add_items(items, raw_2nd, source="2ndstreet", category=cat)
                        if not got:
                            break
                        time.sleep(1.2)
                    except Exception as e:
                        print(f"[2ndstreet/{cat}] 抓取發生錯誤: {e}")
                        traceback.print_exc()
                        failed_sources.add("2ndstreet")
                        break

        if ENABLE_ECORING:
            mode_label = f"首次全掃 (最大 {eco_max_pages} 頁)" if eco_initial_full_scan else f"常態掃描 (前 {eco_max_pages} 頁)"
            print(f"[eco] 執行模式：{mode_label}，專注全包包入口。")
            for cat, url in ECORING_URLS.items():
                try:
                    base_u = clean_url(url)
                    collected_raw = []
                    seen_page_signatures = set()
                    for pg in range(1, eco_max_pages + 1):
                        sep = "&" if "?" in base_u else "?"
                        target_u = base_u if pg == 1 else f"{base_u}{sep}page={pg}"
                        print(f"[eco/{cat}/p{pg}] 開始抓取 Eco Ring：{target_u}")
                        if not safe_goto(page, target_u):
                            if pg == 1:
                                failed_sources.add("eco")
                            break
                        page.wait_for_timeout(1800)
                        _scroll_simple(page)
                        page_items = extract_ecoring_items(page, fallback_url=target_u)
                        sig = tuple(sorted(i["id"] for i in page_items))

                        # 翻頁遇到空頁面或內容與上一頁重複時自動中斷停止
                        if pg > 1 and (not page_items or sig in seen_page_signatures):
                            print(f"[eco/{cat}/p{pg}] 已無更多新包款，停止翻頁。")
                            break
                        seen_page_signatures.add(sig)
                        collected_raw.extend(page_items)

                        if pg == 1:
                            for _ in range(2):
                                if not _try_click_ecoring_more(page):
                                    break
                                _scroll_simple(page)
                                collected_raw.extend(extract_ecoring_items(page, fallback_url=target_u))
                        time.sleep(0.6)

                    if not collected_raw:
                        print(f"[eco/{cat}] 沒有解析到任何商品，視為本次抓取失敗。")
                        failed_sources.add("eco")
                    got_eco = _filter_and_add_items(items, collected_raw, source="eco", category=cat)
                    print(f"[eco/{cat}] 抓取完成，成功取得 {len(got_eco)} 筆有效包款。")
                except Exception as e:
                    print(f"[eco/{cat}] 抓取發生錯誤: {e}")
                    traceback.print_exc()
                    failed_sources.add("eco")

        browser.close()
    return items, failed_sources


def _post_tg_message(bot_token, chat_id, text, disable_preview=True):
    api_url = f"https://api.telegram.org/bot{bot_token}/sendMessage"
    data = urllib.parse.urlencode({
        "chat_id": chat_id,
        "text": text,
        "parse_mode": "HTML",
        "disable_web_page_preview": "true" if disable_preview else "false",
    }).encode("utf-8")
    req = urllib.request.Request(api_url, data=data, method="POST")
    with urllib.request.urlopen(req, timeout=15) as resp:
        raw_body = resp.read().decode("utf-8")
        parsed = json.loads(raw_body)
        if not parsed.get("ok"):
            raise RuntimeError(f"Telegram API 回傳失敗: {raw_body}")
        return parsed


def _post_tg_photo_bytes(bot_token, chat_id, img_url, caption):
    req_img = urllib.request.Request(
        img_url,
        headers={"User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) Chrome/124.0 Safari/537.36"},
    )
    with urllib.request.urlopen(req_img, timeout=15) as r_img:
        img_bytes = r_img.read()

    boundary = "----TgPhotoBoundary7MA4YWxkTrZu0gW"
    api_url = f"https://api.telegram.org/bot{bot_token}/sendPhoto"

    parts = []
    for k, v in (
        ("chat_id", str(chat_id)),
        ("caption", caption[:1024]),
        ("parse_mode", "HTML"),
    ):
        parts.append(
            f"--{boundary}\r\n"
            f'Content-Disposition: form-data; name="{k}"\r\n\r\n'
            f"{v}\r\n".encode("utf-8")
        )

    parts.append(
        f"--{boundary}\r\n"
        f'Content-Disposition: form-data; name="photo"; filename="bag.jpg"\r\n'
        f"Content-Type: image/jpeg\r\n\r\n".encode("utf-8")
        + img_bytes
        + f"\r\n--{boundary}--\r\n".encode("utf-8")
    )

    body = b"".join(parts)
    req = urllib.request.Request(
        api_url,
        data=body,
        headers={"Content-Type": f"multipart/form-data; boundary={boundary}"},
        method="POST",
    )
    with urllib.request.urlopen(req, timeout=25) as resp:
        raw_body = resp.read().decode("utf-8")
        parsed = json.loads(raw_body)
        if not parsed.get("ok"):
            raise RuntimeError(f"Telegram sendPhoto 回傳失敗: {raw_body}")
        return parsed


def _status_tag(item):
    if item.get("price_dropped") or item.get("is_price_drop") or "sale" in (item.get("tags") or []):
        return "已降價"
    return "新上架"


def _send_single_source_group(bot_token, chat_id, source_key, source_items, new_count=0, updated_str=""):
    prioritized = sorted(
        source_items,
        key=lambda x: (0 if _status_tag(x) == "新上架" else 1),
    )
    target_items = prioritized[:MAX_NOTIFY_ITEMS]
    if not target_items:
        return True

    if source_key == "eco":
        title_text = "✨ <b>【ECO 即時更新】</b>"
        fallback_url = ECORING_URLS["bag"]
    else:
        title_text = "✨ <b>【2nd STREET 即時更新】</b>"
        fallback_url = BASE

    summary_header = title_text
    if updated_str:
        summary_header += f"\n🕒 {html.escape(updated_str)}"
    elif source_key != "eco" and new_count:
        summary_header += f"\n新掃入 +{new_count}"
    if CATALOG_URL:
        cat_u = html.escape(CATALOG_URL.strip())
        summary_header += f"\n🌐 <a href='{cat_u}'>開啟網頁圖鑑</a>"

    try:
        _post_tg_message(bot_token, chat_id, summary_header, disable_preview=True)
    except Exception as e:
        print(f"[TG/{source_key}] 標題通知發送失敗: {e}")

    sent_ok = True
    for idx, item in enumerate(target_items, start=1):
        b = html.escape(str(item.get("brand") or brand_of(item.get("name", ""))))
        n = html.escape(str(item.get("name") or item.get("title") or "未命名商品"))
        u = html.escape(str(item.get("url") or fallback_url))
        img_url = str(item.get("image") or item.get("img") or "").strip()
        p = int(item.get("price") or 0)
        tag = html.escape(_status_tag(item))
        src_tag = html.escape(_source_label(item))

        caption = (
            f"[{src_tag}｜{tag}] <b>{b}</b> - NT${p:,}\n"
            f"{n}\n"
            f"<a href='{u}'>前往賣場</a>"
        )

        try:
            if img_url:
                _post_tg_photo_bytes(bot_token, chat_id, img_url, caption)
            else:
                _post_tg_message(bot_token, chat_id, caption, disable_preview=False)
            print(f"[TG/{source_key}] 第 {idx}/{len(target_items)} 筆商品推播完成。")
            time.sleep(0.5)
        except Exception as e:
            sent_ok = False
            print(f"[TG/{source_key}] 第 {idx}/{len(target_items)} 筆商品推播失敗: {e}")
            traceback.print_exc()

    return sent_ok


def send_dedup_report(bot_token, chat_id, new_scanned_items, newly_notified_items, updated_str=""):
    if not new_scanned_items:
        return True

    notified_ids = {i.get("id") for i in newly_notified_items}

    lines = ["📋 <b>【上新去重紀錄】</b>"]
    if updated_str:
        lines.append(f"🕒 {html.escape(updated_str)}")

    for src_key, src_title in (("2ndstreet", "2ND STREET"), ("eco", "ECO")):
        src_new = [i for i in new_scanned_items if _normalize_source_key(i.get("source")) == src_key]
        if not src_new:
            continue
        sent_n = sum(1 for i in src_new if i.get("id") in notified_ids)
        skip_n = len(src_new) - sent_n
        lines.append(
            f"\n<b>{src_title}</b>：掃描 {len(src_new)} 件｜首推 {sent_n} 件｜已去重 {skip_n} 件"
        )

    if CATALOG_URL:
        lines.append(f"\n🌐 <a href='{html.escape(CATALOG_URL.strip())}'>開啟網頁圖鑑</a>")

    try:
        _post_tg_message(bot_token, chat_id, "\n".join(lines), disable_preview=True)
        print("[TG] 上新去重紀錄已回傳。")
        return True
    except Exception as e:
        print(f"[TG] 上新去重紀錄回傳失敗: {e}")
        return False


def send_tg_notification(
    notify_items,
    new_count=0,
    updated_str="",
    test_mode=False,
    new_scanned_items=None,
):
    bot_token = os.environ.get("TG_BOT_TOKEN", "").strip()
    chat_id = os.environ.get("TG_CHAT_ID", "").strip()
    if not bot_token or not chat_id:
        print("[TG] 未設定 TG_BOT_TOKEN 或 TG_CHAT_ID，跳過發送。")
        return False

    if test_mode:
        cat_line = f"\n🌐 <a href='{html.escape(CATALOG_URL.strip())}'>開啟網頁圖鑑</a>" if CATALOG_URL else ""
        try:
            _post_tg_message(
                bot_token,
                chat_id,
                f"🧪 <b>【2nd STREET 即時更新】</b>{cat_line}\n"
                "• [2ND STREET｜新上架] <b>LOUIS VUITTON</b> - NT$18,000\n"
                "  <a href='https://store.2ndstreet.com.tw'>前往賣場</a>",
                disable_preview=True,
            )
            _post_tg_message(
                bot_token,
                chat_id,
                f"🧪 <b>【ECO 即時更新】</b>{cat_line}\n"
                "• [ECO｜新上架] <b>CHANEL</b> - NT$45,000\n"
                f"  <a href='{html.escape(ECORING_URLS['bag'])}'>前往賣場</a>",
                disable_preview=True,
            )
            print("[TG] 雙站點測試通知已送出。")
            return True
        except Exception as e:
            print(f"[TG] 測試通知發送失敗: {e}")
            traceback.print_exc()
            return False

    filtered_notify = [i for i in notify_items if is_within_price_limit(i)]
    filtered_notify = sorted(
        filtered_notify,
        key=lambda x: (0 if _status_tag(x) == "新上架" else 1),
    )

    ok_2nd = True
    ok_eco = True

    if filtered_notify:
        second_items = [i for i in filtered_notify if _normalize_source_key(i.get("source")) != "eco"]
        eco_items = [i for i in filtered_notify if _normalize_source_key(i.get("source")) == "eco"]

        if second_items:
            ok_2nd = _send_single_source_group(bot_token, chat_id, "2ndstreet", second_items, new_count=new_count, updated_str=updated_str)
        else:
            print("[TG/2ndstreet] 本次無新的新上架或已降價包款，無需推播。")

        if eco_items:
            ok_eco = _send_single_source_group(bot_token, chat_id, "eco", eco_items, new_count=0, updated_str=updated_str)
        else:
            print("[TG/eco] 本次無新的新上架或已降價包款，無需推播。")
    else:
        print("[TG] 本次無新的新上架或已降價包款（且金額需在上限內），無需商品圖文推播。")

    ok_report = send_dedup_report(
        bot_token,
        chat_id,
        new_scanned_items=new_scanned_items or [],
        newly_notified_items=filtered_notify,
        updated_str=updated_str,
    )

    return ok_2nd and ok_eco and ok_report


def save_pending_notify(notify_queue, new_count, updated_summary, new_scanned_items):
    payload = {
        "new_count": new_count,
        "updated_summary": updated_summary,
        "notify_queue": notify_queue,
        "new_scanned_items": new_scanned_items,
    }
    PENDING_NOTIFY_FILE.write_text(
        json.dumps(payload, ensure_ascii=False, indent=1),
        encoding="utf-8",
    )
    print(f"[TG] 已暫存待推播資料至 {PENDING_NOTIFY_FILE}，等待 git push 完成後發送。")


def flush_pending_notify():
    if not PENDING_NOTIFY_FILE.exists():
        print("[TG] 無待推播暫存檔，略過。")
        return
    try:
        data = json.loads(PENDING_NOTIFY_FILE.read_text("utf-8"))
        send_tg_notification(
            data.get("notify_queue") or [],
            new_count=int(data.get("new_count") or 0),
            updated_str=str(data.get("updated_summary") or ""),
            test_mode=False,
            new_scanned_items=data.get("new_scanned_items") or [],
        )
    finally:
        try:
            PENDING_NOTIFY_FILE.unlink()
        except Exception:
            pass


def load_previous_items():
    if not DATA_FILE.exists():
        return {}
    try:
        data = json.loads(DATA_FILE.read_text("utf-8"))
    except Exception as e:
        print(f"[DB] 讀取舊 results.json 失敗，改以空基準處理: {e}")
        return {}

    rows = data.get("items", []) if isinstance(data, dict) else (data if isinstance(data, list) else [])
    prev = {
        i["id"]: i for i in rows
        if isinstance(i, dict) and {"id", "first_seen", "price"} <= set(i)
    }
    prev = {k: v for k, v in prev.items() if is_within_price_limit(v)}
    if BAG_ONLY:
        prev = {k: v for k, v in prev.items() if is_bag(v.get("name", ""))}
    if TARGET_BRANDS:
        prev = {k: v for k, v in prev.items() if is_target_brand(v.get("name", ""))}
    return prev


def merge_with_previous(current, prev):
    current = {k: v for k, v in current.items() if is_within_price_limit(v)}
    if prev and len(current) < len(prev) * MIN_KEEP_RATIO:
        sys.exit("異常：本次抓取筆數過少，中止覆蓋資料。")

    has_prev = bool(prev)
    now_dt = datetime.now(timezone.utc).astimezone(TZ_TAIPEI)
    now = now_dt.strftime(TIME_FMT)

    fresh_new_items = []
    fresh_other_items = []
    existing_updated = []
    notify_new_queue = []
    notify_drop_queue = []
    new_scanned_items = []

    for pid, it in current.items():
        old = prev.get(pid)
        it["tags"] = sorted(it["tags"])
        src_key = _normalize_source_key(it.get("source"))
        it["source"] = src_key
        it["source_label"] = "ECO" if src_key == "eco" else "2ND STREET"

        has_orig_drop = bool(it["orig_price"] and it["orig_price"] > it["price"])

        if old is None:
            it["first_seen"] = now if has_prev else "1970-01-01 00:00:00"
            it["price_dropped"] = has_orig_drop
            it["is_new"] = not it["price_dropped"]
            it["price_history"] = [{"t": now, "p": it["price"]}]
            it["is_fresh_scan"] = True

            it["brand"] = brand_of(it["name"])
            it["title"] = it["name"]
            it["image"] = it["img"]
            it["is_price_drop"] = it["price_dropped"]

            status_key = "drop" if it["price_dropped"] else "new"
            it["notified_state"] = {"status": status_key, "price": it["price"]}

            if it["is_new"]:
                fresh_new_items.append(it)
                new_scanned_items.append(it)
            else:
                fresh_other_items.append(it)

            if has_prev or NOTIFY_ON_FIRST_RUN:
                if it["is_new"]:
                    notify_new_queue.append(it)
                else:
                    notify_drop_queue.append(it)
        else:
            norm_first_seen = format_taipei_str(old["first_seen"])
            it["first_seen"] = norm_first_seen

            hist = []
            for h in old.get("price_history", []):
                if isinstance(h, dict):
                    hist.append({**h, "t": format_taipei_str(h.get("t"))})
            if not hist or hist[-1]["p"] != it["price"]:
                hist.append({"t": now, "p": it["price"]})
            it["price_history"] = hist

            fs_dt = parse_to_taipei_dt(norm_first_seen) or now_dt
            age = now_dt - fs_dt
            is_hist_drop = it["price"] < old["price"]

            it["price_dropped"] = has_orig_drop or is_hist_drop or bool(old.get("price_dropped"))
            it["is_new"] = (age.days < NEW_DAYS) and not it["price_dropped"]
            it["is_fresh_scan"] = False

            it["brand"] = brand_of(it["name"])
            it["title"] = it["name"]
            it["image"] = it["img"]
            it["is_price_drop"] = it["price_dropped"]

            prev_notified = old.get("notified_state") or {}
            prev_status = prev_notified.get("status")
            prev_price = prev_notified.get("price")

            should_notify = False
            if has_prev or NOTIFY_ON_FIRST_RUN:
                if it["is_new"] and prev_status not in ("new", "drop"):
                    should_notify = True
                elif it["price_dropped"] and (
                    prev_status != "drop" or (prev_price is not None and it["price"] < prev_price)
                ):
                    should_notify = True

            if it["is_new"]:
                new_scanned_items.append(it)

            if should_notify:
                status_key = "new" if it["is_new"] else "drop"
                it["notified_state"] = {"status": status_key, "price": it["price"]}
                if it["is_new"]:
                    notify_new_queue.append(it)
                else:
                    notify_drop_queue.append(it)
            else:
                it["notified_state"] = prev_notified if prev_notified else {
                    "status": "new" if it["is_new"] else ("drop" if it["price_dropped"] else "seen"),
                    "price": it["price"],
                }

            existing_updated.append(it)

    ordered_result = fresh_new_items + fresh_other_items + existing_updated
    notify_queue = notify_new_queue + notify_drop_queue
    new_count = len(fresh_new_items) + len(fresh_other_items) if has_prev else 0
    updated_summary = f"{now}（新掃入 +{new_count}）"

    return (
        ordered_result,
        now,
        updated_summary,
        new_count,
        notify_queue,
        new_scanned_items,
    )


def analyze_hourly_distribution(items):
    hourly_counts = {h: 0 for h in range(24)}
    total_valid = 0

    for item in items:
        first_seen = item.get("first_seen")
        if not first_seen or str(first_seen).startswith("1970"):
            continue
        dt = parse_to_taipei_dt(first_seen)
        if not dt:
            continue
        hourly_counts[dt.hour] += 1
        total_valid += 1

    peak_hours = (
        sorted(hourly_counts.keys(), key=lambda h: hourly_counts[h], reverse=True)[:3]
        if total_valid > 0
        else []
    )
    return {
        "total_analyzed": total_valid,
        "hourly_counts": hourly_counts,
        "peak_hours": peak_hours,
    }


def save_results(items, now, updated_summary, new_count):
    hourly_stats = analyze_hourly_distribution(items)
    payload = {
        "updated": format_taipei_str(now),
        "new_count": new_count,
        "updated_summary": updated_summary,
        "sources": ["2ndstreet", "eco"],
        "hourly_stats": hourly_stats,
        "items": items,
    }
    DATA_FILE.write_text(
        json.dumps(payload, ensure_ascii=False, indent=1),
        encoding="utf-8",
    )
    print(
        f"[DB] 已寫入 {DATA_FILE}：更新時間 {updated_summary}，"
        f"共 {len(items)} 筆商品（分析 {hourly_stats['total_analyzed']} 筆時間資料）。"
    )


def rebuild_hourly_stats_only():
    if not DATA_FILE.exists():
        print(f"[DB] 找不到 {DATA_FILE}，無法重算。")
        return
    data = json.loads(DATA_FILE.read_text("utf-8"))
    items = data.get("items") if isinstance(data, dict) else []
    stats = analyze_hourly_distribution(items or [])
    if isinstance(data, dict):
        data["hourly_stats"] = stats
        DATA_FILE.write_text(json.dumps(data, ensure_ascii=False, indent=1), encoding="utf-8")
    print(f"[DB] 已重算並寫回 hourly_stats（共 {stats['total_analyzed']} 筆，熱門時段：{stats['peak_hours']}）。")


def main():
    args = set(sys.argv[1:])

    if "--rebuild-stats" in args:
        rebuild_hourly_stats_only()
        return

    if "--notify-only" in args:
        flush_pending_notify()
        return

    if "--analyze" in args:
        prev = load_previous_items()
        stats = analyze_hourly_distribution(list(prev.values()))
        print("\n📊 歷史商品上架時間（熱點時段）分析：")
        print(f"總分析筆數：{stats['total_analyzed']} 筆\n")
        for h in range(24):
            cnt = stats["hourly_counts"][h]
            bar = "█" * (cnt // 2) if cnt > 0 else ""
            print(f"  {h:02d}:00 ~ {h:02d}:59  [{cnt:3d} 筆] {bar}")
        if stats["peak_hours"]:
            peaks = "、".join(f"{h:02d}:00" for h in stats["peak_hours"])
            print(f"\n🔥 最常上架的熱門時段為：{peaks}")
        return

    if "--test-tg" in args:
        send_tg_notification([], new_count=0, updated_str=format_taipei_str(datetime.now(TZ_TAIPEI)), test_mode=True)
        return

    if "--force-time" not in args and not is_within_active_hours():
        now_str = datetime.now(timezone.utc).astimezone(TZ_TAIPEI).strftime(TIME_FMT)
        print(f"[TIME] 目前台灣時間 {now_str} 不在掃入時段（{ACTIVE_START_HOUR:02d}:00～{ACTIVE_END_HOUR:02d}:00），略過本次掃描。")
        return

    debug = "--debug" in args
    no_notify = "--no-notify" in args
    force_notify = "--force-notify" in args

    prev = load_previous_items()
    eco_initial_full_scan = not _has_eco_baseline(prev)

    current, failed_sources = crawl(debug, eco_initial_full_scan=eco_initial_full_scan)

    # 某個來源抓取不完整時，保留它上次的資料：
    # 否則缺的商品會被當成下架，下次又被當成「新上架」而重複推播
    if failed_sources:
        print(f"[WARN] 以下來源本次抓取不完整：{sorted(failed_sources)}，保留這些來源的舊資料。")
        for pid, old in prev.items():
            if _normalize_source_key(old.get("source")) in failed_sources and pid not in current:
                carried = dict(old)
                carried["tags"] = set(old.get("tags") or [])
                current[pid] = carried

    if not current:
        sys.exit("一筆都沒抓到。")

    (
        items,
        now,
        updated_summary,
        new_count,
        notify_queue,
        new_scanned_items,
    ) = merge_with_previous(current, prev)
    save_results(items, now, updated_summary, new_count)

    queue_to_send = items[:3] if (force_notify and not notify_queue) else notify_queue

    if no_notify:
        save_pending_notify(queue_to_send, new_count, updated_summary, new_scanned_items)
    else:
        send_tg_notification(
            queue_to_send,
            new_count=new_count,
            updated_str=updated_summary,
            test_mode=False,
            new_scanned_items=new_scanned_items,
        )


if __name__ == "__main__":
    main()
