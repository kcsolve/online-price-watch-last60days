#!/usr/bin/env python3
"""
香港消委會「網上價格一覽通」零儲存（Stateless）單店必買精選與自動推送工具

核心設計：
- 零本地資料庫：直接拉取消委會每日開放數據 (pricewatch.json) + 香港政府 data.gov.hk
  Historical Archive API 即時抽樣計算歷史價格，用完即棄。
- 以單一超市 (#6) 為中心，結合：
  - #3 歷史低價 & 踢爆假減價（對比過去 N 日抽樣最低價與中位數）
  - #4 獨市最平（對比全場「第二平」競爭超市，而非最高價）
  - #5 單位性價比分析（解析容量／重量／數量，計算每 100g / 100ml / 卷 / 隻 單價）
  - 優惠折實價解析（買1送1、買N件$X、買N件慳$X、第2件$1、第2件半價、折數、贈品）
- 支援自動推送至 Telegram Bot、Discord Webhook、Email (SMTP)。
"""

from __future__ import annotations

import argparse
import concurrent.futures
import datetime as dt
import gzip
import html
import json
import os
import re
import smtplib
import statistics
import sys
import unicodedata
import urllib.error
import urllib.parse
import urllib.request
from dataclasses import dataclass, field
from email.mime.multipart import MIMEMultipart
from email.mime.text import MIMEText
from typing import Any, Dict, List, Optional, Tuple

from web_generator import write_static_site

PRICEWATCH_JSON_URL = "https://online-price-watch.consumer.org.hk/opw/opendata/pricewatch.json"
HIST_LIST_URL = "https://api.data.gov.hk/v1/historical-archive/list-file-versions"
HIST_GET_URL = "https://api.data.gov.hk/v1/historical-archive/get-file"

STORE_LABELS: Dict[str, str] = {
    "WELLCOME": "惠康",
    "PARKNSHOP": "百佳",
    "JASONS": "Market Place",
    "AEON": "AEON",
    "MANNINGS": "萬寧",
    "WATSONS": "屈臣氏",
    "DCHFOOD": "大昌食品",
    "LUNGFUNG": "龍豐",
    "SASA": "莎莎",
}

# 高頻日常必需品分類加分關鍵字（用於每日必買精選排序）
ESSENTIAL_KEYWORDS = (
    "米", "食油", "食用油", "紙巾", "廁紙", "衛生紙", "洗衣", "洗潔精", "柔順劑",
    "牛奶", "鮮奶", "雞蛋", "咖啡", "茶", "即食麵", "意粉", "麵包", "醬油", "豉油",
    "沐浴", "洗髮", "牙膏", "飲品", "汽水", "水", "果汁", "豆奶", "紙尿片", "罐頭",
)

# ---------------------------------------------------------------------------
# Data Models
# ---------------------------------------------------------------------------


@dataclass
class OfferInfo:
    effective_price: float
    min_qty: int
    raw_zh: str
    raw_en: str
    kind: str  # "bogo", "bundle", "discount", "gift", "none"
    is_gift_or_bogo: bool = False


@dataclass
class UnitInfo:
    quantity: float
    unit_type: str  # "100ml", "100g", "卷", "隻", "片", "包", "罐", "支", "粒", "個", "盒", "條"
    display_label: str  # e.g. "每100ml", "每100g", "每卷"


@dataclass
class ProductAnalysis:
    code: str
    brand: str
    name: str
    cat1: str
    cat2: str
    cat3: str
    store: str
    shelf_price: float
    effective_price: float
    offer: OfferInfo

    # #4 獨市最平（對比第二平超市）+ 全場各店折實價
    competitor_count: int = 0
    second_best_store: Optional[str] = None
    second_best_price: Optional[float] = None
    beat_second_amount: float = 0.0
    beat_second_pct: float = 0.0
    all_store_prices: List[Tuple[str, float]] = field(default_factory=list)

    # #5 單位性價比
    unit: Optional[UnitInfo] = None
    unit_price: Optional[float] = None
    cat_unit_median: Optional[float] = None
    cat_unit_rank: Optional[int] = None
    cat_unit_total: int = 0
    unit_vs_median_pct: float = 0.0

    # #3 歷史低價分析（來自 data.gov.hk）
    hist_samples: int = 0
    hist_min: Optional[float] = None
    hist_median: Optional[float] = None
    vs_hist_median_pct: float = 0.0
    is_hist_low: bool = False
    is_fake_promo: bool = False

    # 綜合分數與標籤
    score: float = 0.0
    tags: List[str] = field(default_factory=list)

    @property
    def display_name(self) -> str:
        if self.brand and self.brand.lower() not in self.name.lower():
            return f"{self.brand} {self.name}"
        return self.name

    @property
    def offer_discount_pct(self) -> float:
        if self.shelf_price <= 0:
            return 0.0
        return max(0.0, (self.shelf_price - self.effective_price) / self.shelf_price * 100.0)


# ---------------------------------------------------------------------------
# HTTP & Data Fetching (Stateless)
# ---------------------------------------------------------------------------


def http_get_json(url: str, timeout: int = 30) -> Any:
    req = urllib.request.Request(
        url,
        headers={
            "User-Agent": "HK-PriceWatch-Digest/1.0 (+https://data.gov.hk)",
            "Accept": "application/json",
            "Accept-Encoding": "gzip",
        },
    )
    with urllib.request.urlopen(req, timeout=timeout) as resp:
        raw = resp.read()
        if resp.headers.get("Content-Encoding", "").lower() == "gzip" or raw[:2] == b"\x1f\x8b":
            raw = gzip.decompress(raw)
        return json.loads(raw.decode("utf-8"))


def fetch_live_pricewatch(local_json: Optional[str] = None) -> List[Dict[str, Any]]:
    if local_json:
        with open(local_json, "r", encoding="utf-8") as f:
            return json.load(f)
    return http_get_json(PRICEWATCH_JSON_URL, timeout=45)


def fetch_historical_snapshots(
    days: int = 90,
    max_samples: int = 10,
    max_workers: int = 5,
    reference_date: Optional[dt.date] = None,
) -> Tuple[List[Tuple[str, List[Dict[str, Any]]]], Optional[str]]:
    """
    從 data.gov.hk Historical Archive API 抽樣拉取過去 N 日嘅歷史 pricewatch.json。
    完全留喺記憶體處理，零本地儲存。
    """
    if days <= 0 or max_samples <= 0:
        return [], None

    today = reference_date or dt.date.today()
    end_date = today - dt.timedelta(days=1)
    start_date = today - dt.timedelta(days=days)

    params = urllib.parse.urlencode(
        {
            "url": PRICEWATCH_JSON_URL,
            "start": start_date.strftime("%Y%m%d"),
            "end": end_date.strftime("%Y%m%d"),
        }
    )
    list_url = f"{HIST_LIST_URL}?{params}"

    try:
        meta = http_get_json(list_url, timeout=30)
    except Exception as exc:
        return [], f"無法查詢 data.gov.hk 歷史版本清單：{exc}"

    timestamps: List[str] = meta.get("timestamps", [])
    if not timestamps:
        return [], "data.gov.hk 在指定日期範圍內未有歷史版本"

    # 均勻抽樣 max_samples 個時間點（確保包含最早與較近嘅版本）
    if len(timestamps) <= max_samples:
        chosen = timestamps
    else:
        step = (len(timestamps) - 1) / float(max_samples - 1)
        chosen = sorted({timestamps[int(round(i * step))] for i in range(max_samples)})

    def _download_one(ts: str) -> Optional[Tuple[str, List[Dict[str, Any]]]]:
        q = urllib.parse.urlencode({"url": PRICEWATCH_JSON_URL, "time": ts})
        try:
            payload = http_get_json(f"{HIST_GET_URL}?{q}", timeout=45)
            if isinstance(payload, list):
                return ts, payload
        except Exception:
            return None
        return None

    snapshots: List[Tuple[str, List[Dict[str, Any]]]] = []
    with concurrent.futures.ThreadPoolExecutor(max_workers=max_workers) as pool:
        for res in pool.map(_download_one, chosen):
            if res is not None:
                snapshots.append(res)

    snapshots.sort(key=lambda x: x[0])
    if not snapshots:
        return [], "歷史快照下載失敗，已自動跳過歷史低價分析"
    return snapshots, None


# ---------------------------------------------------------------------------
# Offer & Unit Parsing
# ---------------------------------------------------------------------------


def normalize_text(s: str) -> str:
    return unicodedata.normalize("NFKC", s or "").strip()


def _expand_offer_tiers(zh: str, en: str) -> List[Tuple[str, str]]:
    """將以 `/` 分隔嘅多層優惠（如「買4件$106 / 買6件$150」）拆分成獨立優惠段逐一計價。"""
    zh_parts = [p.strip() for p in re.split(r"\s*/\s*", zh) if p.strip()] if zh else []
    en_parts = [p.strip() for p in re.split(r"\s*/\s*", en) if p.strip()] if en else []
    if len(zh_parts) > 1 or len(en_parts) > 1:
        if len(zh_parts) == len(en_parts):
            return list(zip(zh_parts, en_parts))
        pairs: List[Tuple[str, str]] = []
        max_len = max(len(zh_parts), len(en_parts))
        for i in range(max_len):
            zp = zh_parts[i] if i < len(zh_parts) else (zh_parts[-1] if zh_parts else "")
            ep = en_parts[i] if i < len(en_parts) else (en_parts[-1] if en_parts else "")
            pairs.append((zp, ep))
        return pairs
    return [(zh, en)]


def parse_best_offer(shelf_price: float, offers_for_store: List[Dict[str, Any]]) -> OfferInfo:
    """解析單一超市嘅所有優惠（含 `/` 多層階梯優惠），計算最低折實單價及標記買一送一／贈品。"""
    best = OfferInfo(
        effective_price=shelf_price,
        min_qty=1,
        raw_zh="",
        raw_en="",
        kind="none",
        is_gift_or_bogo=False,
    )

    tiers: List[Tuple[str, str]] = []
    for o in offers_for_store:
        zh = normalize_text(o.get("zh-Hant", ""))
        en = normalize_text(o.get("en", ""))
        if not zh and not en:
            continue
        tiers.extend(_expand_offer_tiers(zh, en))

    for zh, en in tiers:
        if not zh and not en:
            continue

        eff = shelf_price
        qty = 1
        kind = "discount"
        is_gift_or_bogo = False

        # 1) 買 N 送 M (Buy N get M free)
        m = re.search(r"Buy\s+(\d+)\s+get\s+(\d+)\s+free", en, re.I) or re.search(
            r"買\s*(\d+)\s*件?\s*送\s*(\d+)\s*件?", zh
        )
        if m:
            n_buy, m_free = int(m.group(1)), int(m.group(2))
            if n_buy > 0 and m_free > 0:
                eff = shelf_price * n_buy / (n_buy + m_free)
                qty = n_buy + m_free
                kind = "bogo"
                is_gift_or_bogo = True

        # 2) 買第2件$X (Buy Second for $X)
        elif re.search(r"Buy\s+Second\s+for\s+\$([\d.]+)", en, re.I) or re.search(
            r"第\s*2\s*件\s*\$([\d.]+)", zh
        ):
            m2 = re.search(r"Buy\s+Second\s+for\s+\$([\d.]+)", en, re.I) or re.search(
                r"第\s*2\s*件\s*\$([\d.]+)", zh
            )
            second_p = float(m2.group(1))
            eff = (shelf_price + second_p) / 2.0
            qty = 2
            kind = "bundle"
            if second_p <= 1.0:
                is_gift_or_bogo = True

        # 3) 第2件半價 / 半價
        elif re.search(r"(?:2nd|second).*half\s+price", en, re.I) or re.search(r"第\s*2\s*件.*半價", zh):
            eff = shelf_price * 0.75
            qty = 2
            kind = "bundle"
        elif re.search(r"half\s+price", en, re.I) or "半價" in zh:
            eff = shelf_price * 0.5
            qty = 1
            kind = "discount"

        # 4) 買 N 件 $X (N for $X / Buy N at $X / Buy N item(s) for $X)
        elif re.search(
            r"(?:^(\d+)\s+for|Buy\s+(\d+)\s+(?:item\(s\)\s+)?(?:at|for))\s+\$([\d.]+)", en, re.I
        ) or re.search(r"(?:買\s*(\d+)\s*件\s*\$([\d.]+)|\$([\d.]+)\s*任揀\s*(\d+)\s*件)", zh):
            m_en = re.search(
                r"(?:^(\d+)\s+for|Buy\s+(\d+)\s+(?:item\(s\)\s+)?(?:at|for))\s+\$([\d.]+)", en, re.I
            )
            if m_en:
                n_cnt = int(m_en.group(1) or m_en.group(2))
                total_p = float(m_en.group(3))
            else:
                m_zh = re.search(
                    r"(?:買\s*(\d+)\s*件\s*\$([\d.]+)|\$([\d.]+)\s*任揀\s*(\d+)\s*件)", zh
                )
                if m_zh.group(1):
                    n_cnt = int(m_zh.group(1))
                    total_p = float(m_zh.group(2))
                else:
                    total_p = float(m_zh.group(3))
                    n_cnt = int(m_zh.group(4))
            if n_cnt > 0 and total_p > 0:
                eff = total_p / n_cnt
                qty = n_cnt
                kind = "bundle"

        # 5) 買 N 件慳 $X (Buy N to save $X)
        elif re.search(r"Buy\s+(\d+)\s+(?:to\s+)?save\s+\$([\d.]+)", en, re.I) or re.search(
            r"買\s*(\d+)\s*件\s*慳\s*\$([\d.]+)", zh
        ):
            m5 = re.search(r"Buy\s+(\d+)\s+(?:to\s+)?save\s+\$([\d.]+)", en, re.I) or re.search(
                r"買\s*(\d+)\s*件\s*慳\s*\$([\d.]+)", zh
            )
            n_cnt = int(m5.group(1))
            save_amt = float(m5.group(2))
            if n_cnt > 0 and save_amt > 0:
                eff = max(0.01, shelf_price - save_amt / n_cnt)
                qty = n_cnt
                kind = "bundle"

        # 6) 買 N 件慳 X% / X% off / 折
        elif re.search(r"(\d+(?:\.\d+)?)%\s*off", en, re.I) or re.search(
            r"save\s+(\d+(?:\.\d+)?)%", en, re.I
        ):
            m6 = re.search(r"(\d+(?:\.\d+)?)%\s*off", en, re.I) or re.search(
                r"save\s+(\d+(?:\.\d+)?)%", en, re.I
            )
            pct = float(m6.group(1))
            if 0 < pct < 100:
                eff = shelf_price * (1.0 - pct / 100.0)
                m_qty = re.search(r"(?:Buy\s+|^)(\d+)\b", en, re.I)
                qty = int(m_qty.group(1)) if m_qty else 1
                kind = "discount"

        # 7) 贈品 / 送禮
        if re.search(r"送|贈|換購|free|gift", f"{zh} {en}", re.I):
            is_gift_or_bogo = True
            if kind == "discount" and eff >= shelf_price:
                kind = "gift"

        # 確保折實價唔會因為異常文字大過原價
        eff = min(shelf_price, round(eff, 2))
        if (
            (eff < best.effective_price)
            or (eff == best.effective_price and qty < best.min_qty)
            or (eff == best.effective_price and is_gift_or_bogo and not best.is_gift_or_bogo)
            or (best.kind == "none" and (zh or en))
        ):
            best = OfferInfo(
                effective_price=eff,
                min_qty=qty,
                raw_zh=zh or en,
                raw_en=en or zh,
                kind=kind,
                is_gift_or_bogo=is_gift_or_bogo,
            )

    return best


LIQUID_EQUIV_CATS = (
    "沐浴露", "洗手液", "洗髮", "洗頭水", "護髮", "潤髮", "洗衣液", "柔順劑", "洗潔精",
)


def parse_unit_info(
    name_zh: str, name_en: str, cat2: str = "", cat3: str = ""
) -> Optional[UnitInfo]:
    """從中英文商品名稱與分類解析標準比較單位（支援卷數、抽/張、ml/g液體統一、重量及數量）。"""
    zh = normalize_text(name_zh)
    en = normalize_text(name_en)
    cat_ctx = f"{cat2} {cat3}"

    # 0A) 廁紙／卷裝廚房紙：優先以「卷數」統一比價（避免誤食 (150克/卷) 或 (2000克) 而無法跨牌子比卷）
    if any(k in cat_ctx for k in ("衛生紙", "廁紙", "廚房萬用紙")) or "卷裝" in zh:
        m_rm = re.search(r"(\d+)\s*卷裝?\s*[xX\*×]\s*(\d+)", zh) or re.search(
            r"(\d+)\s*[xX\*×]\s*(\d+)\s*卷", zh
        )
        if m_rm:
            a, b = float(m_rm.group(1)), float(m_rm.group(2))
            if a > 0 and b > 0:
                return UnitInfo(quantity=a * b, unit_type="卷", display_label="每卷")
        m_r = re.search(r"(\d+)\s*卷", zh) or re.search(r"(\d+)\s*rolls?\b", en, re.I)
        if m_r:
            val = float(m_r.group(1))
            if val > 0:
                return UnitInfo(quantity=val, unit_type="卷", display_label="每卷")

    # 0B) 面紙／抹手紙／抽取式廚房紙：優先以「抽／張」（每100抽／每100張）統一比價
    #     例：「(180抽 x 2層) 5包裝」-> 180 * 5 = 900抽（唔會誤乘「2層」！）
    #     例：「250張X3」-> 750張；「70張 x 3包裝」-> 210張
    m_pull = re.search(r"(\d+)\s*(抽|組|張)", zh)
    if m_pull and (
        any(k in cat_ctx for k in ("紙品", "面紙", "抹手紙", "廚房")) or m_pull.group(2) in ("抽", "張")
    ):
        per_unit = float(m_pull.group(1))
        unit_char = "抽" if m_pull.group(2) in ("抽", "組") else "張"
        # 搵外包裝數（例如「5包裝」「5盒裝」「x 3包裝」「X3」，排除「x 2層」「x 3層」）
        pack_mult = 1.0
        m_pack_after = re.search(r"(\d+)\s*(?:包|盒)裝?", zh)
        m_x_num = re.search(rf"{int(per_unit)}\s*(?:抽|組|張)\s*[xX\*×]\s*(\d+)(?!\s*層)", zh)
        if m_x_num:
            pack_mult = float(m_x_num.group(1))
        elif m_pack_after:
            pack_mult = float(m_pack_after.group(1))
        total_sheets = per_unit * pack_mult
        if total_sheets > 0:
            u_type = f"100{unit_char}"
            return UnitInfo(quantity=total_sheets / 100.0, unit_type=u_type, display_label=f"每100{unit_char}")

    liquid_equiv = any(k in cat_ctx for k in LIQUID_EQUIV_CATS)

    # 1) Multipack + metric unit: e.g. "6 x 330ml", "330ml x 6", "330毫升x6"
    for text in (en, zh):
        m = re.search(
            r"(\d+(?:\.\d+)?)\s*[xX\*×]\s*(\d+(?:\.\d+)?)\s*(ml|l|cl|g|gm|kg|毫升|公升|克|公斤|千克)\b",
            text,
            re.I,
        )
        if m:
            mult, val, raw_u = float(m.group(1)), float(m.group(2)), m.group(3).lower()
            return _normalize_metric(mult * val, raw_u, liquid_equiv=liquid_equiv)

        m = re.search(
            r"(\d+(?:\.\d+)?)\s*(ml|l|cl|g|gm|kg|毫升|公升|克|公斤|千克)\s*[xX\*×]\s*(\d+(?:\.\d+)?)",
            text,
            re.I,
        )
        if m:
            val, raw_u, mult = float(m.group(1)), m.group(2).lower(), float(m.group(3))
            return _normalize_metric(mult * val, raw_u, liquid_equiv=liquid_equiv)

    # 2) Single metric unit: e.g. "500ml", "1.5L", "5公斤", "510GM"
    for text in (en, zh):
        m = re.search(
            r"(\d+(?:\.\d+)?)\s*(ml|l|cl|g|gm|kg|毫升|公升|克|公斤|千克)(?![a-zA-Z])",
            text,
            re.I,
        )
        if m:
            val, raw_u = float(m.group(1)), m.group(2).lower()
            if val > 0:
                return _normalize_metric(val, raw_u, liquid_equiv=liquid_equiv)

    # 3) Multipack count-based units (e.g. "50支 x 3", "80片 x 3", "3 x 12卷", "80pcs x 3")
    zh_count_units = "卷|隻|片|包|罐|支|粒|條|盒|個"
    m_mc1 = re.search(rf"(\d+)\s*({zh_count_units})裝?\s*[xX\*×]\s*(\d+)", zh)
    if m_mc1:
        val, label, mult = float(m_mc1.group(1)), m_mc1.group(2), float(m_mc1.group(3))
        if val > 0 and mult > 0:
            return UnitInfo(quantity=val * mult, unit_type=label, display_label=f"每{label}")

    m_mc2 = re.search(rf"(\d+)\s*[xX\*×]\s*(\d+)\s*({zh_count_units})", zh)
    if m_mc2:
        mult, val, label = float(m_mc2.group(1)), float(m_mc2.group(2)), m_mc2.group(3)
        if val > 0 and mult > 0:
            return UnitInfo(quantity=val * mult, unit_type=label, display_label=f"每{label}")

    en_multi_count = [
        (r"(\d+)\s*rolls?\s*[xX\*×]\s*(\d+)", "卷"),
        (r"(\d+)\s*[xX\*×]\s*(\d+)\s*rolls?\b", "卷"),
        (r"(\d+)\s*slices?\s*[xX\*×]\s*(\d+)", "片"),
        (r"(\d+)\s*(?:pcs?|pieces?|sheets?|'s)\s*[xX\*×]\s*(\d+)", "片"),
    ]
    for pat, label in en_multi_count:
        m_emc = re.search(pat, en, re.I)
        if m_emc:
            a, b = float(m_emc.group(1)), float(m_emc.group(2))
            if a > 0 and b > 0:
                return UnitInfo(quantity=a * b, unit_type=label, display_label=f"每{label}")

    # 4) Single count-based units (rolls, eggs, slices, packs, cans, pieces)
    zh_count_map = [
        (r"(\d+)\s*卷", "卷"),
        (r"(\d+)\s*隻", "隻"),
        (r"(\d+)\s*片", "片"),
        (r"(\d+)\s*包", "包"),
        (r"(\d+)\s*罐", "罐"),
        (r"(\d+)\s*支", "支"),
        (r"(\d+)\s*粒", "粒"),
        (r"(\d+)\s*條", "條"),
        (r"(\d+)\s*盒", "盒"),
        (r"(\d+)\s*個", "個"),
    ]
    for pat, label in zh_count_map:
        m = re.search(pat, zh)
        if m:
            val = float(m.group(1))
            if val > 0:
                return UnitInfo(quantity=val, unit_type=label, display_label=f"每{label}")

    en_count_map = [
        (r"(\d+)\s*rolls?\b", "卷"),
        (r"(\d+)\s*slices?\b", "片"),
        (r"(\d+)\s*(?:pcs?|pieces?|'s)\b", "片" if "濕紙巾" in cat_ctx or "衛生巾" in cat_ctx else "件"),
    ]
    for pat, label in en_count_map:
        m = re.search(pat, en, re.I)
        if m:
            val = float(m.group(1))
            if val > 0:
                return UnitInfo(quantity=val, unit_type=label, display_label=f"每{label}")

    return None


def _normalize_metric(total_val: float, raw_u: str, liquid_equiv: bool = False) -> Optional[UnitInfo]:
    if total_val <= 0:
        return None
    if raw_u in ("ml", "毫升"):
        lbl = "每100ml/g" if liquid_equiv else "每100ml"
        return UnitInfo(quantity=total_val / 100.0, unit_type="100ml", display_label=lbl)
    if raw_u == "cl":
        lbl = "每100ml/g" if liquid_equiv else "每100ml"
        return UnitInfo(quantity=(total_val * 10.0) / 100.0, unit_type="100ml", display_label=lbl)
    if raw_u in ("l", "公升"):
        lbl = "每100ml/g" if liquid_equiv else "每100ml"
        return UnitInfo(quantity=(total_val * 1000.0) / 100.0, unit_type="100ml", display_label=lbl)
    if raw_u in ("g", "gm", "克"):
        if liquid_equiv:
            return UnitInfo(quantity=total_val / 100.0, unit_type="100ml", display_label="每100ml/g")
        return UnitInfo(quantity=total_val / 100.0, unit_type="100g", display_label="每100g")
    if raw_u in ("kg", "公斤", "千克"):
        if liquid_equiv:
            return UnitInfo(quantity=(total_val * 1000.0) / 100.0, unit_type="100ml", display_label="每100ml/g")
        return UnitInfo(quantity=(total_val * 1000.0) / 100.0, unit_type="100g", display_label="每100g")
    return None


# ---------------------------------------------------------------------------
# Core Analysis Engine (#6 Store-Centric + #5 Unit + #4 2nd-Best + #3 History)
# ---------------------------------------------------------------------------


def extract_store_effective_prices(
    item: Dict[str, Any],
) -> Dict[str, Tuple[float, OfferInfo]]:
    """回傳單一產品在各超市嘅 (標價, OfferInfo)。"""
    offers_by_store: Dict[str, List[Dict[str, Any]]] = {}
    for o in item.get("offers", []):
        sc = o.get("supermarketCode")
        if sc:
            offers_by_store.setdefault(sc, []).append(o)

    result: Dict[str, Tuple[float, OfferInfo]] = {}
    for p in item.get("prices", []):
        sc = p.get("supermarketCode")
        try:
            shelf = float(p.get("price"))
        except (TypeError, ValueError):
            continue
        if not sc or shelf <= 0:
            continue
        offer = parse_best_offer(shelf, offers_by_store.get(sc, []))
        result[sc] = (shelf, offer)
    return result


def build_history_index(
    snapshots: List[Tuple[str, List[Dict[str, Any]]]],
    target_store: str,
) -> Dict[str, List[float]]:
    """從歷史快照提取目標超市（若無則取全場最低）嘅歷史折實價列表。"""
    store_hist: Dict[str, List[float]] = {}
    market_hist: Dict[str, List[float]] = {}

    for _ts, items in snapshots:
        for item in items:
            code = item.get("code")
            if not code:
                continue
            prices = extract_store_effective_prices(item)
            if not prices:
                continue
            if target_store in prices:
                store_hist.setdefault(code, []).append(prices[target_store][1].effective_price)
            min_p = min(v[1].effective_price for v in prices.values())
            market_hist.setdefault(code, []).append(min_p)

    # 優先使用目標超市自身歷史價；若目標超市歷史點數不足 3 個，退回全場最低價歷史作參考
    merged: Dict[str, List[float]] = {}
    for code, m_prices in market_hist.items():
        s_prices = store_hist.get(code, [])
        merged[code] = s_prices if len(s_prices) >= 3 else m_prices
    return merged


def analyze_store(
    live_data: List[Dict[str, Any]],
    target_store: str,
    snapshots: List[Tuple[str, List[Dict[str, Any]]]],
    min_savings: float = 4.0,
) -> Dict[str, Any]:
    """以 target_store (#6) 為中心，執行 #5、#4、#3 聯合分析。"""
    hist_index = build_history_index(snapshots, target_store) if snapshots else {}

    analyses: List[ProductAnalysis] = []

    for item in live_data:
        store_prices = extract_store_effective_prices(item)
        if target_store not in store_prices:
            continue

        shelf_price, offer = store_prices[target_store]
        eff_price = offer.effective_price

        brand = normalize_text(item.get("brand", {}).get("zh-Hant") or item.get("brand", {}).get("en", ""))
        name_zh = normalize_text(item.get("name", {}).get("zh-Hant") or item.get("name", {}).get("en", ""))
        name_en = normalize_text(item.get("name", {}).get("en", ""))
        cat1 = normalize_text(item.get("cat1Name", {}).get("zh-Hant", ""))
        cat2 = normalize_text(item.get("cat2Name", {}).get("zh-Hant", ""))
        cat3 = normalize_text(item.get("cat3Name", {}).get("zh-Hant", ""))

        pa = ProductAnalysis(
            code=item.get("code", ""),
            brand=brand,
            name=name_zh,
            cat1=cat1,
            cat2=cat2,
            cat3=cat3,
            store=target_store,
            shelf_price=shelf_price,
            effective_price=eff_price,
            offer=offer,
        )

        # ---- #4 獨市平：對比全場第二平超市 + 記錄所有超市折實價 ----
        all_sp = sorted(
            [(sc, v[1].effective_price) for sc, v in store_prices.items()],
            key=lambda x: (x[1], 0 if x[0] == target_store else 1),
        )
        pa.all_store_prices = all_sp
        others = [(sc, v[1].effective_price) for sc, v in store_prices.items() if sc != target_store]
        pa.competitor_count = len(others)
        if others:
            others.sort(key=lambda x: x[1])
            pa.second_best_store, pa.second_best_price = others[0]
            pa.beat_second_amount = round(pa.second_best_price - eff_price, 2)
            if pa.second_best_price > 0:
                pa.beat_second_pct = (pa.beat_second_amount / pa.second_best_price) * 100.0

        # ---- #5 單位價解析 ----
        unit = parse_unit_info(name_zh, name_en, cat2=cat2, cat3=cat3)
        if unit and unit.quantity > 0:
            pa.unit = unit
            pa.unit_price = round(eff_price / unit.quantity, 2)

        # ---- #3 歷史低價 & 踢爆假減價 ----
        h_prices = hist_index.get(pa.code, [])
        pa.hist_samples = len(h_prices)
        if len(h_prices) >= 3:
            pa.hist_min = min(h_prices)
            pa.hist_median = round(statistics.median(h_prices), 2)
            if pa.hist_median > 0:
                pa.vs_hist_median_pct = (pa.hist_median - eff_price) / pa.hist_median * 100.0

            # 破歷史低價：低於或等於歷史最低價，且比平時中位數平至少 10%（排除全年不變價）
            if eff_price <= pa.hist_min * 1.005 and pa.vs_hist_median_pct >= 10.0:
                pa.is_hist_low = True

            # 假減價偵測：有優惠標籤，但折實價仍高於或接近平時中位數（無實質平過平時）
            if (offer.kind != "none" or offer.raw_zh) and pa.vs_hist_median_pct <= 1.0 and eff_price >= pa.hist_median * 0.99:
                pa.is_fake_promo = True

        analyses.append(pa)

    # ---- #5 同類單位性價比排名（按 cat3 + unit_type，若樣本 < 3 則回退至 cat2 + unit_type）----
    cat3_groups: Dict[Tuple[str, str], List[ProductAnalysis]] = {}
    cat2_groups: Dict[Tuple[str, str], List[ProductAnalysis]] = {}
    for pa in analyses:
        if pa.unit and pa.unit_price is not None:
            cat3_groups.setdefault((pa.cat3 or pa.cat2, pa.unit.unit_type), []).append(pa)
            cat2_groups.setdefault((pa.cat2 or pa.cat1, pa.unit.unit_type), []).append(pa)

    for pa in analyses:
        if not pa.unit or pa.unit_price is None:
            continue
        grp = cat3_groups.get((pa.cat3 or pa.cat2, pa.unit.unit_type), [])
        if len(grp) < 3:
            grp = cat2_groups.get((pa.cat2 or pa.cat1, pa.unit.unit_type), [])
        if len(grp) < 3:
            continue

        unit_prices = sorted(x.unit_price for x in grp if x.unit_price is not None)
        pa.cat_unit_median = round(statistics.median(unit_prices), 2)
        pa.cat_unit_total = len(unit_prices)
        # 1-based rank
        pa.cat_unit_rank = sum(1 for u in unit_prices if u < pa.unit_price) + 1
        if pa.cat_unit_median > 0:
            pa.unit_vs_median_pct = (pa.cat_unit_median - pa.unit_price) / pa.cat_unit_median * 100.0

    # ---- 綜合「筍度評分」& 標籤 ----
    for pa in analyses:
        score = 0.0
        tags: List[str] = []

        # #3 歷史低價加權
        if pa.is_hist_low:
            score += 35.0 + min(25.0, pa.vs_hist_median_pct)
            tags.append("🔥破歷史低價")
        elif pa.vs_hist_median_pct >= 12.0:
            score += min(25.0, pa.vs_hist_median_pct * 1.1)
            tags.append(f"📉低過平時{pa.vs_hist_median_pct:.0f}%")

        # 假減價懲罰
        if pa.is_fake_promo:
            score -= 30.0
            tags.append("⚠️無平過平時")

        # #4 獨市最平（贏第二平超市）加權
        if pa.beat_second_amount >= min_savings and pa.beat_second_pct >= 10.0:
            score += min(35.0, pa.beat_second_pct * 1.1) + min(15.0, pa.beat_second_amount * 0.4)
            tags.append("🏆獨市最平")
        elif pa.beat_second_amount > 0 and pa.beat_second_pct >= 5.0:
            score += min(12.0, pa.beat_second_pct * 0.6)

        # #5 單位性價比加權
        if pa.cat_unit_rank == 1 and pa.cat_unit_total >= 4 and pa.unit_vs_median_pct >= 20.0:
            score += 20.0
            tags.append("⚖️同類單位冠軍")
        elif pa.unit_vs_median_pct >= 25.0 and pa.cat_unit_total >= 4:
            score += 10.0
            tags.append(f"⚖️單位價平{pa.unit_vs_median_pct:.0f}%")

        # 🎁 買一送一 / 贈品加權
        if pa.offer.kind == "bogo":
            score += 22.0
            tags.append("🎁買送優惠")
        elif pa.offer.is_gift_or_bogo:
            score += 14.0
            tags.append("🎁贈品/特惠")
        elif pa.offer_discount_pct >= 20.0:
            score += min(15.0, pa.offer_discount_pct * 0.4)

        # 日用品加分
        cat_text = f"{pa.cat1} {pa.cat2} {pa.cat3} {pa.name}"
        if any(k in cat_text for k in ESSENTIAL_KEYWORDS):
            score += 8.0

        # 實際慳銀碼門檻（避免極細額 $1 減價佔據榜首）
        real_saving = max(
            pa.beat_second_amount,
            (pa.hist_median - pa.effective_price) if pa.hist_median else 0.0,
            pa.shelf_price - pa.effective_price,
        )
        if real_saving < min_savings:
            score *= 0.45

        pa.score = round(score, 2)
        pa.tags = tags

    def _diversify(
        items: List[ProductAnalysis],
        max_same_price: int = 1,
        max_same_brand_cat: int = 2,
    ) -> List[ProductAnalysis]:
        """避免同品牌同細類嘅唔同口味／尺碼連續洗版，保持精選榜多樣性。"""
        seen_price: Dict[Tuple[str, str, float], int] = {}
        seen_bc: Dict[Tuple[str, str], int] = {}
        result_list: List[ProductAnalysis] = []
        for a in items:
            b_key = (a.brand or a.name[:4]).lower()
            c_key = a.cat3 or a.cat2 or a.cat1
            pk = (b_key, c_key, round(a.effective_price, 1))
            bc = (b_key, c_key)
            if seen_price.get(pk, 0) >= max_same_price:
                continue
            if seen_bc.get(bc, 0) >= max_same_brand_cat:
                continue
            seen_price[pk] = seen_price.get(pk, 0) + 1
            seen_bc[bc] = seen_bc.get(bc, 0) + 1
            result_list.append(a)
        return result_list

    # 分組精選榜單（去重防洗版）
    top_overall = _diversify(
        sorted(
            [a for a in analyses if not a.is_fake_promo and a.score >= 25.0],
            key=lambda x: x.score,
            reverse=True,
        )
    )

    hist_lows = _diversify(
        sorted(
            [
                a
                for a in analyses
                if a.is_hist_low
                and a.hist_median is not None
                and (a.hist_median - a.effective_price) >= min_savings
            ],
            key=lambda x: (x.vs_hist_median_pct, (x.hist_median or 0) - x.effective_price),
            reverse=True,
        )
    )

    unique_cheapest = _diversify(
        sorted(
            [
                a
                for a in analyses
                if a.beat_second_amount >= min_savings and a.beat_second_pct >= 12.0 and not a.is_fake_promo
            ],
            key=lambda x: (x.beat_second_pct, x.beat_second_amount),
            reverse=True,
        )
    )

    unit_champs = _diversify(
        sorted(
            [
                a
                for a in analyses
                if a.cat_unit_rank == 1
                and a.cat_unit_total >= 4
                and a.unit_vs_median_pct >= 25.0
                and not a.is_fake_promo
            ],
            key=lambda x: (x.unit_vs_median_pct, x.score),
            reverse=True,
        )
    )

    bogo_gifts = _diversify(
        sorted(
            [a for a in analyses if a.offer.is_gift_or_bogo and not a.is_fake_promo],
            key=lambda x: (x.offer.kind == "bogo", x.score),
            reverse=True,
        )
    )

    fake_promos = sorted(
        [a for a in analyses if a.is_fake_promo and a.offer.raw_zh],
        key=lambda x: (x.effective_price - (x.hist_median or x.effective_price)),
        reverse=True,
    )

    return {
        "store": target_store,
        "store_label": STORE_LABELS.get(target_store, target_store),
        "total_products": len(analyses),
        "history_snapshot_count": len(snapshots),
        "all_analyses": analyses,
        "top_overall": top_overall,
        "hist_lows": hist_lows,
        "unique_cheapest": unique_cheapest,
        "unit_champs": unit_champs,
        "bogo_gifts": bogo_gifts,
        "fake_promos": fake_promos,
    }


# ---------------------------------------------------------------------------
# Report Formatters (Plain Text / Markdown, Telegram HTML, Discord, Email HTML)
# ---------------------------------------------------------------------------


def _fmt_num(v: float) -> str:
    """$10.0 -> $10, $18.9 -> $18.9，減少小數點雜訊。"""
    s = f"{v:.1f}"
    return s[:-2] if s.endswith(".0") else s


SHORT_STORE_LABELS: Dict[str, str] = {
    "WELLCOME": "惠康",
    "PARKNSHOP": "百佳",
    "JASONS": "MP",
    "AEON": "AEON",
    "MANNINGS": "萬寧",
    "WATSONS": "屈臣氏",
    "DCHFOOD": "大昌",
    "LUNGFUNG": "龍豐",
    "SASA": "莎莎",
}


def _short_name(pa: ProductAnalysis, max_len: int = 22) -> str:
    """精簡品名：縮短單位字眼、去除冗長括號備註與英文副標，避免手機斷行。"""
    cleaned = pa.display_name
    # 移除長括號備註（超過 4 字嘅補充說明）及純英文括號
    cleaned = re.sub(r"\s*\([A-Za-z0-9\s.,'/-]+\)", "", cleaned)
    cleaned = re.sub(r"\s*\([^)]{5,}\)", "", cleaned)
    if re.search(r"[\u4e00-\u9fff]{3,}", cleaned):
        cleaned = re.sub(r"\s+[A-Za-z][A-Za-z'&-]{2,}(?:\s+[A-Za-z][A-Za-z'&-]{2,})*", "", cleaned)
    # 壓縮單位同符號
    cleaned = cleaned.replace("毫升", "ml").replace("公升", "L").replace("公斤", "kg").replace("克", "g")
    cleaned = re.sub(r"\s*[xX×]\s*", "×", cleaned)
    cleaned = re.sub(r"\s*-\s*", " ", cleaned)
    cleaned = re.sub(r"\s{2,}", " ", cleaned).strip(" -")
    if len(cleaned) > max_len:
        return cleaned[: max_len - 1].rstrip() + "…"
    return cleaned


def _short_offer_tag(pa: ProductAnalysis) -> str:
    """精簡優惠字眼：買1件送1件 -> 買1送1，買2件$20 -> 2件$20。"""
    raw = (pa.offer.raw_zh or "").strip()
    if pa.offer.kind == "bogo":
        return raw.replace("件", "")
    if pa.offer.min_qty > 1:
        tot = _fmt_num(pa.effective_price * pa.offer.min_qty)
        return f"{pa.offer.min_qty}件${tot}"
    return raw


def _fmt_price_line(pa: ProductAnalysis, hide_bogo_1for1: bool = False) -> str:
    eff = _fmt_num(pa.effective_price)
    if pa.offer.raw_zh and pa.effective_price < pa.shelf_price:
        tag = _short_offer_tag(pa)
        if hide_bogo_1for1 and tag == "買1送1":
            return f"**${eff}/件**"
        if tag:
            return f"**${eff}/件**（{tag}）"
        return f"**${eff}**"
    return f"**${eff}**"


def _fmt_compact_reasons(pa: ProductAnalysis) -> str:
    parts: List[str] = []
    if pa.is_hist_low and pa.hist_median:
        parts.append(f"🔥-{pa.vs_hist_median_pct:.0f}%")
    elif pa.hist_median and pa.vs_hist_median_pct >= 12:
        parts.append(f"📉-{pa.vs_hist_median_pct:.0f}%")

    if pa.beat_second_amount >= 2.0 and pa.second_best_store:
        s2 = SHORT_STORE_LABELS.get(pa.second_best_store, pa.second_best_store)
        parts.append(f"平{s2}${_fmt_num(pa.beat_second_amount)}")

    if not parts and pa.cat_unit_rank == 1 and pa.cat_unit_total >= 4 and pa.unit:
        parts.append("⚖️同類最平")

    return " · ".join(parts[:2])


def format_markdown_report(
    result: Dict[str, Any],
    top_n: int = 5,
    section_n: int = 3,
    history_days: int = 90,
    history_note: Optional[str] = None,
    pages_url: Optional[str] = None,
    include_pages_line: bool = True,
) -> str:
    today_str = dt.date.today().strftime("%m/%d")
    label = result["store_label"]
    shown_codes = set()
    lines: List[str] = []

    lines.append(f"🛒 **【{label}】今日必買 ({today_str})**")
    lines.append("")

    # 1) ⭐ 必掃 Top N（每件 2 行，極簡零重複）
    top_items = result["top_overall"][:top_n]
    lines.append(f"⭐ **必掃 Top {len(top_items)}**")
    if not top_items:
        lines.append("（今日未有達門檻精選）")
    else:
        for i, pa in enumerate(top_items, 1):
            shown_codes.add(pa.code)
            lines.append(f"{i}. **{_short_name(pa, 24)}**")
            reason = _fmt_compact_reasons(pa)
            line2 = f"   {_fmt_price_line(pa)}" + (f" · {reason}" if reason else "")
            lines.append(line2)
    lines.append("")

    # 2) 🏆 獨市平貨（不重複）
    extra_unique = [a for a in result["unique_cheapest"] if a.code not in shown_codes][:section_n]
    if extra_unique:
        lines.append("🏆 **獨市平貨**")
        for pa in extra_unique:
            shown_codes.add(pa.code)
            s2 = SHORT_STORE_LABELS.get(pa.second_best_store or "", pa.second_best_store or "")
            lines.append(
                f"• {_short_name(pa, 18)}｜{_fmt_price_line(pa)} 平{s2}${_fmt_num(pa.beat_second_amount)}"
            )
        lines.append("")

    # 3) 🎁 買一送一（標題已講明，1送1唔再重複括號，非1送1先註明如買2送1）
    extra_bogo = [a for a in result["bogo_gifts"] if a.code not in shown_codes][:section_n]
    if extra_bogo:
        lines.append("🎁 **買一送一**")
        for pa in extra_bogo:
            shown_codes.add(pa.code)
            lines.append(f"• {_short_name(pa, 20)}｜{_fmt_price_line(pa, hide_bogo_1for1=True)}")
        lines.append("")

    # 4) 底部精簡一行
    if result["fake_promos"]:
        lines.append(f"⚠️ 已濾走 {len(result['fake_promos'])} 件假減價")
    elif history_note:
        lines.append(f"ℹ️ {history_note}")

    if pages_url and include_pages_line:
        lines.append(f"🌐 完整互動版：{pages_url}")

    return "\n".join(lines)


def markdown_to_telegram_html(md_text: str) -> str:
    escaped = html.escape(md_text)
    return re.sub(r"\*\*(.+?)\*\*", r"<b>\1</b>", escaped)


def markdown_to_email_html(md_text: str) -> str:
    lines_html: List[str] = []
    for line in md_text.splitlines():
        if not line.strip():
            lines_html.append("<br>")
            continue
        esc = html.escape(line)
        esc = re.sub(r"\*\*(.+?)\*\*", r"<strong>\1</strong>", esc)
        if line.startswith("🛒"):
            lines_html.append(f"<h2 style='margin:0 0 8px;color:#1a1a1a;'>{esc}</h2>")
        elif line.startswith(("⭐", "🔥", "🏆", "⚖️", "🎁", "⚠️")):
            lines_html.append(
                f"<h3 style='margin:14px 0 6px;color:#0f4c81;border-bottom:1px solid #eee;padding-bottom:4px;'>{esc}</h3>"
            )
        elif line.startswith("   "):
            lines_html.append(f"<div style='margin:2px 0 6px 18px;color:#444;font-size:13px;'>{esc.strip()}</div>")
        else:
            lines_html.append(f"<div style='margin:3px 0;font-size:14px;color:#222;'>{esc}</div>")

    body = "\n".join(lines_html)
    return (
        "<!doctype html><html><body style='font-family:-apple-system,BlinkMacSystemFont,Segoe UI,Roboto,sans-serif;"
        "max-width:720px;margin:0 auto;padding:16px;line-height:1.5;background:#fafafa;'>"
        f"<div style='background:#fff;padding:20px;border-radius:10px;border:1px solid #e5e7eb;'>{body}</div>"
        "</body></html>"
    )


# ---------------------------------------------------------------------------
# Push Dispatchers (Telegram Bot / Discord Webhook / Email SMTP)
# ---------------------------------------------------------------------------


def _chunk_text(text: str, limit: int) -> List[str]:
    if len(text) <= limit:
        return [text]
    chunks: List[str] = []
    buf: List[str] = []
    cur_len = 0
    for line in text.splitlines(keepends=True):
        if cur_len + len(line) > limit and buf:
            chunks.append("".join(buf).rstrip())
            buf = [line]
            cur_len = len(line)
        else:
            buf.append(line)
            cur_len += len(line)
    if buf:
        chunks.append("".join(buf).rstrip())
    return chunks


def load_dotenv(path: str = ".env") -> None:
    """純標準庫載入本機 .env（唔會覆蓋系統已設定嘅環境變數）。"""
    if not os.path.isfile(path):
        return
    with open(path, "r", encoding="utf-8") as f:
        for raw in f:
            line = raw.strip()
            if not line or line.startswith("#") or "=" not in line:
                continue
            k, v = line.split("=", 1)
            k = k.strip()
            v = v.strip().strip('"').strip("'")
            if k and k not in os.environ:
                os.environ[k] = v


def push_telegram(
    md_text: str,
    bot_token: str,
    chat_id: str,
    pages_url: Optional[str] = None,
) -> None:
    html_text = markdown_to_telegram_html(md_text)
    url = f"https://api.telegram.org/bot{bot_token}/sendMessage"
    chunks = _chunk_text(html_text, 3900)
    for idx, chunk in enumerate(chunks):
        body: Dict[str, Any] = {
            "chat_id": chat_id,
            "text": chunk,
            "parse_mode": "HTML",
            "disable_web_page_preview": True,
        }
        # 喺最後一段附上原生互動按鈕，取代冗長網址文字
        if pages_url and idx == len(chunks) - 1:
            body["reply_markup"] = {
                "inline_keyboard": [
                    [{"text": "🌐 打開互動網頁（全 9 間超市・掃貨清單）", "url": pages_url}]
                ]
            }
        payload = json.dumps(body).encode("utf-8")
        req = urllib.request.Request(
            url, data=payload, headers={"Content-Type": "application/json"}, method="POST"
        )
        try:
            with urllib.request.urlopen(req, timeout=20) as resp:
                if resp.status >= 300:
                    raise RuntimeError(f"Telegram API HTTP {resp.status}")
        except urllib.error.HTTPError as exc:
            err_body = exc.read().decode("utf-8", errors="replace")
            raise RuntimeError(f"Telegram 推送失敗 (HTTP {exc.code}): {err_body}") from exc


def push_discord(md_text: str, webhook_url: str) -> None:
    for chunk in _chunk_text(md_text, 1900):
        payload = json.dumps({"content": chunk}).encode("utf-8")
        req = urllib.request.Request(
            webhook_url,
            data=payload,
            headers={
                "Content-Type": "application/json",
                "User-Agent": "HK-PriceWatch-Digest/1.0",
            },
            method="POST",
        )
        with urllib.request.urlopen(req, timeout=20) as resp:
            if resp.status >= 300:
                raise RuntimeError(f"Discord Webhook HTTP {resp.status}")


def push_email(
    subject: str,
    md_text: str,
    smtp_host: str,
    smtp_port: int,
    smtp_user: str,
    smtp_pass: str,
    email_from: str,
    email_to: str,
) -> None:
    msg = MIMEMultipart("alternative")
    msg["Subject"] = subject
    msg["From"] = email_from
    msg["To"] = email_to
    msg.attach(MIMEText(md_text, "plain", "utf-8"))
    msg.attach(MIMEText(markdown_to_email_html(md_text), "html", "utf-8"))

    recipients = [addr.strip() for addr in email_to.split(",") if addr.strip()]
    if smtp_port == 465:
        with smtplib.SMTP_SSL(smtp_host, smtp_port, timeout=25) as server:
            server.login(smtp_user, smtp_pass)
            server.sendmail(email_from, recipients, msg.as_string())
    else:
        with smtplib.SMTP(smtp_host, smtp_port, timeout=25) as server:
            server.ehlo()
            server.starttls()
            server.ehlo()
            server.login(smtp_user, smtp_pass)
            server.sendmail(email_from, recipients, msg.as_string())


def dispatch_notifications(
    subject: str,
    md_text: str,
    dry_run: bool = False,
    tg_md_text: Optional[str] = None,
    pages_url: Optional[str] = None,
) -> List[str]:
    sent: List[str] = []
    if dry_run:
        return sent

    tg_token = os.getenv("TELEGRAM_BOT_TOKEN", "").strip()
    tg_chat = os.getenv("TELEGRAM_CHAT_ID", "").strip()
    if tg_token and tg_chat:
        push_telegram(tg_md_text or md_text, tg_token, tg_chat, pages_url=pages_url)
        sent.append("Telegram")

    discord_url = os.getenv("DISCORD_WEBHOOK_URL", "").strip()
    if discord_url:
        push_discord(md_text, discord_url)
        sent.append("Discord")

    smtp_host = os.getenv("SMTP_HOST", "").strip()
    smtp_user = os.getenv("SMTP_USER", "").strip()
    smtp_pass = os.getenv("SMTP_PASS", "").strip()
    email_to = os.getenv("EMAIL_TO", "").strip()
    if smtp_host and smtp_user and smtp_pass and email_to:
        smtp_port = int(os.getenv("SMTP_PORT", "587"))
        email_from = os.getenv("EMAIL_FROM", smtp_user).strip()
        push_email(subject, md_text, smtp_host, smtp_port, smtp_user, smtp_pass, email_from, email_to)
        sent.append("Email")

    return sent


# ---------------------------------------------------------------------------
# CLI Entry Point
# ---------------------------------------------------------------------------


def parse_args() -> argparse.Namespace:
    parser = argparse.ArgumentParser(
        description="香港消委會「樓下超市」零儲存每日精選分析與自動推送工具"
    )
    parser.add_argument(
        "--stores",
        default=os.getenv("TARGET_STORES", "WELLCOME"),
        help=f"目標超市代碼（逗號分隔），可選：{','.join(STORE_LABELS.keys())}（預設：WELLCOME）",
    )
    parser.add_argument(
        "--top",
        type=int,
        default=int(os.getenv("TOP_N", "5")),
        help="綜合必掃總精選顯示數量（預設：5）",
    )
    parser.add_argument(
        "--section-n",
        type=int,
        default=int(os.getenv("SECTION_N", "3")),
        help="各分項精選顯示數量（預設：3）",
    )
    parser.add_argument(
        "--history-days",
        type=int,
        default=int(os.getenv("HISTORY_DAYS", "90")),
        help="由 data.gov.hk 抽樣對比嘅歷史日數（設 0 則跳過，預設：90）",
    )
    parser.add_argument(
        "--history-samples",
        type=int,
        default=int(os.getenv("HISTORY_SAMPLES", "10")),
        help="歷史抽樣快照數量（預設：10）",
    )
    parser.add_argument(
        "--min-savings",
        type=float,
        default=float(os.getenv("MIN_SAVINGS", "4.0")),
        help="最低實際慳銀碼門檻（港幣，預設：4.0）",
    )
    parser.add_argument(
        "--local-json",
        default=None,
        help="（測試用）改用本地 pricewatch.json 檔案而唔下載",
    )
    parser.add_argument(
        "--no-history",
        action="store_true",
        help="跳過 data.gov.hk 歷史低價查詢（快速模式）",
    )
    parser.add_argument(
        "--output-html",
        default=os.getenv("OUTPUT_HTML", ""),
        help="輸出 GitHub Pages 靜態網頁路徑（例：site/index.html）",
    )
    parser.add_argument(
        "--web-all-stores",
        action="store_true",
        help="生成靜態網頁時包含全部 9 間超市供切換（預設只含 --stores，或於 GitHub Actions 開啟）",
    )
    parser.add_argument(
        "--pages-url",
        default=os.getenv("PAGES_URL", ""),
        help="（可選）GitHub Pages 網址，會自動附喺推送訊息底部",
    )
    parser.add_argument(
        "--test-telegram",
        action="store_true",
        help="發送一條測試訊息去 Telegram，驗證 TELEGRAM_BOT_TOKEN 與 TELEGRAM_CHAT_ID 是否正常",
    )
    parser.add_argument(
        "--dry-run",
        action="store_true",
        help="只印出總結，不推送至 Telegram / Discord / Email",
    )
    return parser.parse_args()


def main() -> int:
    load_dotenv()
    args = parse_args()

    if args.test_telegram:
        tg_token = os.getenv("TELEGRAM_BOT_TOKEN", "").strip()
        tg_chat = os.getenv("TELEGRAM_CHAT_ID", "").strip()
        if not tg_token or not tg_chat:
            print("❌ 請先喺 .env 或環境變數設定 TELEGRAM_BOT_TOKEN 同 TELEGRAM_CHAT_ID", file=sys.stderr)
            return 2
        push_telegram(
            "✅ **香港樓下超市精選 Bot 連線測試成功！**\n之後每日會自動為你推送減價精選。\n🌐 https://kcsolve.github.io/online-price-watch-last60days/",
            tg_token,
            tg_chat,
        )
        print("✅ 測試訊息已成功發送去 Telegram！", file=sys.stderr)
        return 0
    stores = [s.strip().upper() for s in args.stores.split(",") if s.strip()]
    invalid = [s for s in stores if s not in STORE_LABELS]
    if invalid:
        print(
            f"❌ 無效超市代碼：{', '.join(invalid)}。可用代碼：{', '.join(STORE_LABELS.keys())}",
            file=sys.stderr,
        )
        return 2

    print("📡 正在讀取消委會最新 pricewatch.json ...", file=sys.stderr)
    live_data = fetch_live_pricewatch(args.local_json)

    snapshots: List[Tuple[str, List[Dict[str, Any]]]] = []
    history_note: Optional[str] = None
    if not args.no_history and args.history_days > 0:
        print(
            f"🕰️ 正在從 data.gov.hk 抽樣拉取過去 {args.history_days} 日歷史快照（{args.history_samples} 個，零本地儲存）...",
            file=sys.stderr,
        )
        snapshots, history_note = fetch_historical_snapshots(
            days=args.history_days,
            max_samples=args.history_samples,
        )
        if history_note:
            print(f"⚠️ {history_note}", file=sys.stderr)

    analyzed_cache: Dict[str, Dict[str, Any]] = {}
    today_str = dt.date.today().strftime("%Y-%m-%d")
    pages_url = args.pages_url.strip() or None

    for store in stores:
        result = analyze_store(
            live_data=live_data,
            target_store=store,
            snapshots=snapshots,
            min_savings=args.min_savings,
        )
        analyzed_cache[store] = result
        report = format_markdown_report(
            result=result,
            top_n=args.top,
            section_n=args.section_n,
            history_days=args.history_days,
            history_note=history_note,
            pages_url=pages_url,
            include_pages_line=True,
        )
        tg_report = format_markdown_report(
            result=result,
            top_n=args.top,
            section_n=args.section_n,
            history_days=args.history_days,
            history_note=history_note,
            pages_url=pages_url,
            include_pages_line=False,
        )
        print(report)
        print("\n" + "=" * 60 + "\n")

        subject = f"🛒【{result['store_label']}】今日必買速報 ({today_str})"
        sent = dispatch_notifications(
            subject=subject,
            md_text=report,
            dry_run=args.dry_run,
            tg_md_text=tg_report,
            pages_url=pages_url,
        )
        if sent:
            print(f"✅ 已成功推送【{result['store_label']}】報告至：{', '.join(sent)}", file=sys.stderr)
        elif not args.dry_run:
            print(
                "ℹ️ 未偵測到 Telegram / Discord / Email 環境變數，已於終端機顯示報告。",
                file=sys.stderr,
            )

    if args.output_html:
        web_stores = list(STORE_LABELS.keys()) if args.web_all_stores else stores
        web_results: Dict[str, Dict[str, Any]] = {}
        for st_code in web_stores:
            if st_code not in analyzed_cache:
                analyzed_cache[st_code] = analyze_store(
                    live_data=live_data,
                    target_store=st_code,
                    snapshots=snapshots,
                    min_savings=args.min_savings,
                )
            web_results[st_code] = analyzed_cache[st_code]

        out_path = write_static_site(
            output_html_path=args.output_html,
            store_results=web_results,
            default_store=stores[0],
            store_labels=STORE_LABELS,
            history_days=args.history_days,
            history_snapshot_count=len(snapshots),
        )
        print(
            f"🌐 已生成靜態網頁（包含 {len(web_results)} 間超市）：{out_path}",
            file=sys.stderr,
        )

    return 0


if __name__ == "__main__":
    raise SystemExit(main())
