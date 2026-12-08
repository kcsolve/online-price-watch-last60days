#!/usr/bin/env python3
"""
GitHub Pages 靜態網頁生成器（單檔自包含 HTML，零外部依賴）。

內置互動功能：
- 9 間超市單行切換（手機版橫向滑動）
- 6 大精選分頁 + 全店即時查價（可搜尋該店全部貨品）
- 折實單價 + 需買件數／總額標示
- 每張卡附各超市簡明比價條
- 排序（綜合／慳最多錢／跌幅最大／價錢低至高／單位最平）+ 快捷過濾膠囊（單買即減／隱藏酒類／隱藏嬰兒寵物）
- 「今日掃貨清單」一鍵勾選、自動計總額與節省金額、一鍵複製貼去 WhatsApp/Notes（純 localStorage）
"""

from __future__ import annotations

import datetime as dt
import json
import os
import re
from collections import Counter
from typing import Any, Dict, List, Tuple


STORE_ACCENTS: Dict[str, str] = {
    "WELLCOME": "#005eb8",
    "PARKNSHOP": "#d97706",
    "JASONS": "#047857",
    "AEON": "#b91c6e",
    "MANNINGS": "#15803d",
    "WATSONS": "#0d9488",
    "DCHFOOD": "#6d28d9",
    "LUNGFUNG": "#4338ca",
    "SASA": "#db2777",
}

STORE_PROMO_URLS: Dict[str, str] = {
    "WELLCOME": "https://www.wellcome.com.hk/zh-hant/promotions",
    "PARKNSHOP": "https://www.pns.hk/zh-hant/promotions",
    "JASONS": "https://www.marketplacehk.com/zh-hant/promotions",
    "AEON": "https://www.aeonstores.com.hk/promotion",
    "MANNINGS": "https://www.mannings.com.hk/latest-offers",
    "WATSONS": "https://www.watsons.com.hk/promotions",
    "DCHFOOD": "https://www.dchfoodmart.com/",
    "LUNGFUNG": "https://www.lungfung.hk/",
    "SASA": "https://www.sasa.com.hk/",
}


def _promo_priority_and_icon(text: str, cnt: int) -> Tuple[float, str]:
    """為即時推廣主題計權重同配圖示（優先展示跨多款貨品嘅大型買送、半價、折數及滿減活動）。"""
    multi_bonus = 100.0 if cnt >= 2 else 0.0
    if re.search(r"買\d+件?送\d+|第2件\$1", text):
        return (multi_bonus + cnt * 2.5 + 80.0, "🎁")
    if re.search(r"半價|50%折扣", text):
        return (multi_bonus + cnt * 2.0 + 60.0, "⚡")
    if re.search(r"折", text):
        return (multi_bonus + cnt * 1.8 + 45.0, "🏷️")
    if re.search(r"慳\s*\$", text):
        m = re.search(r"慳\s*\$([\d.]+)", text)
        amt = float(m.group(1)) if m else 0.0
        return (multi_bonus + cnt * 1.5 + min(25.0, amt * 1.2), "💰")
    return (multi_bonus + float(cnt), "🔥")


def _build_store_promos(res: Dict[str, Any], store_code: str) -> Dict[str, Any]:
    """從該超市當日所有實際優惠即時提煉最熱門推廣活動，供網頁最頂橫額展示。"""
    offer_counter: Counter = Counter()
    promo_product_count = 0
    max_disc = 0.0

    for pa in res.get("all_analyses", []):
        raw = (pa.offer.raw_zh or "").strip()
        if not raw:
            continue
        promo_product_count += 1
        disc = max(pa.offer_discount_pct, pa.vs_hist_median_pct, 0.0)
        if disc > max_disc:
            max_disc = disc
        for part in re.split(r"\s*/\s*", raw):
            p = part.strip()
            if p:
                offer_counter[p] += 1

    ranked = []
    for txt, cnt in offer_counter.items():
        prio, icon = _promo_priority_and_icon(txt, cnt)
        # 簡化過長單一優惠字串作顯示，保留原始關鍵詞作搜尋
        short_lbl = re.sub(r"\.00\b", "", txt)
        short_lbl = re.sub(r"(\.\d)0\b", r"\1", short_lbl)
        if len(short_lbl) > 18:
            short_lbl = short_lbl[:17] + "…"
        ranked.append((prio, cnt, icon, short_lbl, txt))

    ranked.sort(key=lambda x: (-x[0], -x[1]))
    campaigns = [
        {"icon": icon, "label": short_lbl, "query": raw_txt, "count": cnt}
        for _prio, cnt, icon, short_lbl, raw_txt in ranked[:7]
    ]

    return {
        "offer_total": promo_product_count,
        "max_disc_pct": round(max_disc),
        "official_url": STORE_PROMO_URLS.get(store_code, ""),
        "campaigns": campaigns,
    }

HEAT_TAG_DEFS: List[Tuple[str, str, str, str]] = [
    ("hist_low", "🔥 破歷史低價", "hist_low", "#ef4444"),
    ("unique", "🏆 獨市最平", "unique", "#10b981"),
    ("bogo", "🎁 買一送一／贈品", "bogo", "#f59e0b"),
    ("bundle", "💰 多買折實", "overall", "#3b82f6"),
    ("unit", "⚖️ 單位性價比王", "unit", "#8b5cf6"),
]


def _classify_topic_by_category(cat1: str, cat2: str, cat3: str = "") -> Tuple[str, str]:
    """嚴格以消委會官方 cat1 / cat2 分類先行歸組，避免「綠茶潔面乳」誤入茶飲或「牛奶餅」誤入牛奶。"""
    c1 = cat1 or ""
    c2 = cat2 or ""
    if "酒類" in c1:
        return ("alcohol", "酒類")
    if "奶粉" in c1 or "嬰兒" in c1:
        return ("baby", "奶粉／嬰兒")
    if "個人護理" in c1:
        return ("personal", "個人護理")
    if "麵包" in c1:
        return ("bakery", "麵包／早餐")
    if "奶類" in c1:
        return ("dairy", "奶類／蛋類")
    if "飲品" in c1:
        if "咖啡" in c2 or "茶" in c2:
            return ("coffee_tea", "咖啡／茶飲")
        return ("drink", "飲品／汽水")
    if "糖果" in c1 or "餅乾" in c1:
        if "餅乾" in c2:
            return ("biscuit", "餅乾／曲奇")
        return ("snack", "零食／糖果")
    if "家居" in c1 or "寵物" in c1:
        if "紙品" in c2:
            return ("tissue", "紙巾／紙品")
        if "洗衣" in c2 or "清潔" in c2:
            return ("clean", "洗衣／清潔")
        return ("home", "家居／寵物")
    if "米" in c1 and "食油" in c1:
        if "罐頭" in c2:
            return ("canned", "罐頭食品")
        if "米" in c2 or "食用油" in c2 or "煮食油" in c2:
            return ("rice_oil", "米／食油")
        return ("fresh_frozen", "海產／蔬果肉類")
    if "粉麵" in c1 or "煮食" in c1:
        if "調味" in c2 or "煮食用料" in c2:
            return ("sauce", "調味／煮食")
        if "麵" in c2 or "粉" in c2:
            return ("noodle", "粉麵／意粉")
        return ("frozen_bake", "急凍／烘焙")
    return ("other", "其他百貨")


def _build_store_heatmap(res: Dict[str, Any]) -> Dict[str, Any]:
    """計算單一超市嘅優惠熱度流向（促銷 Tag → 官方分類主題）及各分類佔比與平均跌幅。"""
    hot_items = [
        a
        for a in res.get("all_analyses", [])
        if not a.is_fake_promo
        and (
            a.is_hist_low
            or (a.beat_second_amount >= 4.0 and a.beat_second_pct >= 10.0)
            or a.offer.is_gift_or_bogo
            or a.offer_discount_pct >= 10.0
            or (a.cat_unit_rank == 1 and a.cat_unit_total >= 4 and a.unit_vs_median_pct >= 25.0)
        )
    ]

    tag_counts: Counter = Counter()
    tag_discs: Dict[str, List[float]] = {}
    kw_counts: Counter = Counter()
    kw_discs: Dict[str, List[float]] = {}
    kw_meta: Dict[str, str] = {}
    flow_counts: Counter = Counter()
    flow_discs: Dict[Tuple[str, str], List[float]] = {}

    for pa in hot_items:
        kw_id, kw_label = _classify_topic_by_category(pa.cat1, pa.cat2, pa.cat3)
        kw_meta[kw_id] = kw_label
        disc = max(pa.offer_discount_pct, pa.beat_second_pct, pa.vs_hist_median_pct, 0.0)

        kw_counts[kw_id] += 1
        kw_discs.setdefault(kw_id, []).append(disc)

        # 決定所屬熱度 Tag（可歸入多個促銷維度以真實反映流向）
        item_tags: List[str] = []
        if pa.is_hist_low:
            item_tags.append("hist_low")
        if pa.beat_second_amount >= 4.0 and pa.beat_second_pct >= 12.0:
            item_tags.append("unique")
        if pa.offer.is_gift_or_bogo:
            item_tags.append("bogo")
        elif pa.offer.min_qty > 1 and pa.offer_discount_pct >= 10.0:
            item_tags.append("bundle")
        if pa.cat_unit_rank == 1 and pa.cat_unit_total >= 4 and pa.unit_vs_median_pct >= 25.0:
            item_tags.append("unit")

        if not item_tags:
            item_tags.append("bundle")

        for tid in item_tags:
            tag_counts[tid] += 1
            tag_discs.setdefault(tid, []).append(disc)
            flow_counts[(tid, kw_id)] += 1
            flow_discs.setdefault((tid, kw_id), []).append(disc)

    hot_total = len(hot_items)
    total_tag_hits = sum(tag_counts.values()) or 1

    tags_out: List[Dict[str, Any]] = []
    for tid, label, tab_id, color in HEAT_TAG_DEFS:
        cnt = tag_counts.get(tid, 0)
        if cnt <= 0:
            continue
        avg_d = sum(tag_discs[tid]) / len(tag_discs[tid]) if tag_discs.get(tid) else 0.0
        tags_out.append(
            {
                "id": tid,
                "label": label,
                "tab": tab_id,
                "color": color,
                "count": cnt,
                "share": round(cnt / total_tag_hits * 100.0, 1),
                "avg_disc": round(avg_d, 1),
            }
        )

    # Top 8 熱門官方分類主題（把「其他」放後）
    ordered_kws = sorted(
        kw_counts.items(),
        key=lambda x: (x[0] == "other", -x[1]),
    )[:8]
    top_kw_ids = {k for k, _ in ordered_kws}

    kws_out: List[Dict[str, Any]] = []
    for kw_id, cnt in ordered_kws:
        label = kw_meta[kw_id]
        avg_d = sum(kw_discs[kw_id]) / len(kw_discs[kw_id]) if kw_discs.get(kw_id) else 0.0
        kws_out.append(
            {
                "id": kw_id,
                "label": label,
                "count": cnt,
                "share": round(cnt / max(1, hot_total) * 100.0, 1),
                "avg_disc": round(avg_d, 1),
            }
        )

    flows_out: List[List[Any]] = []
    for (tid, kw_id), cnt in flow_counts.most_common():
        if kw_id not in top_kw_ids or cnt <= 0:
            continue
        avg_d = sum(flow_discs[(tid, kw_id)]) / len(flow_discs[(tid, kw_id)])
        flows_out.append([tid, kw_id, cnt, round(avg_d, 1)])

    return {
        "hot_total": hot_total,
        "tags": tags_out,
        "keywords": kws_out,
        "flows": flows_out,
    }


def _calc_max_saving(pa: Any) -> float:
    return round(
        max(
            0.0,
            pa.beat_second_amount,
            (pa.hist_median - pa.effective_price) if pa.hist_median else 0.0,
            pa.shelf_price - pa.effective_price,
        ),
        2,
    )


def _calc_max_discount_pct(pa: Any) -> float:
    return round(
        max(
            0.0,
            pa.beat_second_pct,
            pa.vs_hist_median_pct,
            pa.offer_discount_pct,
        ),
        1,
    )


def _serialize_item(pa: Any, store_labels: Dict[str, str]) -> Dict[str, Any]:
    min_qty = max(1, int(pa.offer.min_qty or 1))
    all_prices = [
        [sc, store_labels.get(sc, sc), round(p, 2)]
        for sc, p in (pa.all_store_prices or [])
    ]
    topic_id, _ = _classify_topic_by_category(pa.cat1, pa.cat2, pa.cat3)
    return {
        "code": pa.code,
        "name": pa.display_name,
        "cat1": pa.cat1,
        "cat2": pa.cat2,
        "cat3": pa.cat3 or pa.cat2,
        "topic": topic_id,
        "shelf_price": round(pa.shelf_price, 2),
        "effective_price": round(pa.effective_price, 2),
        "min_qty": min_qty,
        "bundle_total": round(pa.effective_price * min_qty, 2),
        "offer_text": pa.offer.raw_zh,
        "offer_kind": pa.offer.kind,
        "is_gift_or_bogo": pa.offer.is_gift_or_bogo,
        "offer_discount_pct": round(pa.offer_discount_pct, 1),
        "second_best_store": store_labels.get(pa.second_best_store, pa.second_best_store)
        if pa.second_best_store
        else None,
        "second_best_price": round(pa.second_best_price, 2) if pa.second_best_price is not None else None,
        "beat_second_amount": round(pa.beat_second_amount, 2),
        "beat_second_pct": round(pa.beat_second_pct, 1),
        "all_prices": all_prices,
        "unit_label": pa.unit.display_label.replace("每", "") if pa.unit else None,
        "unit_price": round(pa.unit_price, 2) if pa.unit_price is not None else None,
        "cat_unit_rank": pa.cat_unit_rank,
        "cat_unit_total": pa.cat_unit_total,
        "unit_vs_median_pct": round(pa.unit_vs_median_pct, 1),
        "hist_samples": pa.hist_samples,
        "hist_min": round(pa.hist_min, 2) if pa.hist_min is not None else None,
        "hist_median": round(pa.hist_median, 2) if pa.hist_median is not None else None,
        "vs_hist_median_pct": round(pa.vs_hist_median_pct, 1),
        "is_hist_low": pa.is_hist_low,
        "is_fake_promo": pa.is_fake_promo,
        "max_saving": _calc_max_saving(pa),
        "max_discount_pct": _calc_max_discount_pct(pa),
        "score": round(pa.score, 1),
    }


def _build_compact_catalog(
    store_results: Dict[str, Dict[str, Any]],
) -> List[List[Any]]:
    """
    建立去重壓縮嘅全店貨品索引，支援瀏覽器「分類先行」搜尋及「同類牌子同量比價」。
    每項格式：[code, brand, name, cat1, cat2, cat3, topic, unit_label, {store_code: [eff, shelf, min_qty, offer_zh, unit_price, hist_med, flags]}]
    flags bitmask: 1=is_hist_low, 2=is_fake_promo
    """
    merged: Dict[str, List[Any]] = {}
    for code, res in store_results.items():
        for pa in res.get("all_analyses", []):
            entry = merged.get(pa.code)
            if entry is None:
                topic_id, _ = _classify_topic_by_category(pa.cat1, pa.cat2, pa.cat3)
                entry = [
                    pa.code,
                    pa.brand,
                    pa.display_name,
                    pa.cat1,
                    pa.cat2,
                    pa.cat3 or pa.cat2,
                    topic_id,
                    pa.unit.display_label.replace("每", "") if pa.unit else "",
                    {},
                ]
                merged[pa.code] = entry
            flags = (1 if pa.is_hist_low else 0) | (2 if pa.is_fake_promo else 0)
            entry[8][code] = [
                round(pa.effective_price, 2),
                round(pa.shelf_price, 2),
                max(1, int(pa.offer.min_qty or 1)),
                pa.offer.raw_zh,
                round(pa.unit_price, 2) if pa.unit_price is not None else None,
                round(pa.hist_median, 2) if pa.hist_median is not None else None,
                flags,
            ]
    return list(merged.values())


def build_web_payload(
    store_results: Dict[str, Dict[str, Any]],
    default_store: str,
    store_labels: Dict[str, str],
    history_days: int,
    history_snapshot_count: int,
    max_per_tab: int = 35,
) -> Dict[str, Any]:
    hkt = dt.timezone(dt.timedelta(hours=8))
    now_hkt = dt.datetime.now(hkt)

    stores_data: Dict[str, Any] = {}
    store_order: List[str] = []

    for code, res in store_results.items():
        if res["total_products"] == 0:
            continue
        store_order.append(code)
        stores_data[code] = {
            "code": code,
            "label": res["store_label"],
            "accent": STORE_ACCENTS.get(code, "#2563eb"),
            "total": res["total_products"],
            "promos": _build_store_promos(res, code),
            "heat": _build_store_heatmap(res),
            "tabs": {
                "overall": [_serialize_item(x, store_labels) for x in res["top_overall"][:max_per_tab]],
                "hist_low": [_serialize_item(x, store_labels) for x in res["hist_lows"][:max_per_tab]],
                "unique": [_serialize_item(x, store_labels) for x in res["unique_cheapest"][:max_per_tab]],
                "unit": [_serialize_item(x, store_labels) for x in res["unit_champs"][:max_per_tab]],
                "bogo": [_serialize_item(x, store_labels) for x in res["bogo_gifts"][:max_per_tab]],
                "fake": [_serialize_item(x, store_labels) for x in res["fake_promos"][:max_per_tab]],
            },
        }

    return {
        "generated_at": now_hkt.strftime("%Y-%m-%d %H:%M HKT"),
        "date": now_hkt.strftime("%Y-%m-%d"),
        "default_store": default_store if default_store in stores_data else (store_order[0] if store_order else ""),
        "store_order": store_order,
        "store_labels": store_labels,
        "history_days": history_days,
        "history_snapshot_count": history_snapshot_count,
        "stores": stores_data,
        "catalog": _build_compact_catalog(store_results),
    }


def render_static_html(payload: Dict[str, Any]) -> str:
    safe_json = json.dumps(payload, ensure_ascii=False, separators=(",", ":")).replace("</", "<\\/")
    date_str = payload.get("date", "")

    return f"""<!DOCTYPE html>
<html lang="zh-HK">
<head>
  <meta charset="utf-8" />
  <meta name="viewport" content="width=device-width, initial-scale=1" />
  <title>🛒 香港樓下超市每日必買精選 ({date_str})</title>
  <meta name="description" content="零儲存即時分析香港消委會網上價格一覽通與 data.gov.hk 歷史數據：單店必掃精選、破歷史低價、獨市最平、單位性價比王、買一送一、防伏假減價及掃貨清單。" />
  <style>
    :root {{
      --bg: #f4f6f9;
      --surface: #ffffff;
      --surface-2: #f8fafc;
      --text: #0f172a;
      --muted: #64748b;
      --border: #e2e8f0;
      --accent: #005eb8;
      --danger: #dc2626;
      --success: #059669;
      --warn: #d97706;
      --purple: #7c3aed;
      --shadow: 0 2px 10px rgba(15, 23, 42, 0.05);
      --radius: 14px;
    }}
    @media (prefers-color-scheme: dark) {{
      :root {{
        --bg: #0b1120;
        --surface: #111827;
        --surface-2: #1e293b;
        --text: #f1f5f9;
        --muted: #94a3b8;
        --border: #273449;
        --shadow: 0 4px 16px rgba(0, 0, 0, 0.35);
      }}
    }}
    * {{ box-sizing: border-box; }}
    body {{
      margin: 0;
      font-family: -apple-system, BlinkMacSystemFont, "Segoe UI", "PingFang HK", "Microsoft JhengHei", sans-serif;
      background: var(--bg);
      color: var(--text);
      line-height: 1.5;
    }}
    .wrap {{
      max-width: 1120px;
      margin: 0 auto;
      padding: 14px 14px 96px;
    }}
    /* Top live supermarket promo banner */
    .promo-banner {{
      background: linear-gradient(135deg, color-mix(in srgb, var(--accent) 13%, var(--surface)), var(--surface));
      border: 1px solid color-mix(in srgb, var(--accent) 40%, var(--border));
      border-left: 5px solid var(--accent);
      border-radius: var(--radius);
      padding: 12px 15px;
      box-shadow: var(--shadow);
      margin-bottom: 12px;
      display: flex;
      flex-direction: column;
      gap: 9px;
    }}
    .promo-top {{
      display: flex;
      flex-wrap: wrap;
      justify-content: space-between;
      align-items: center;
      gap: 8px;
    }}
    .promo-heading {{
      font-size: 0.9rem;
      font-weight: 800;
      display: flex;
      align-items: center;
      flex-wrap: wrap;
      gap: 6px;
    }}
    .promo-stat {{
      font-size: 0.76rem;
      font-weight: 700;
      padding: 2px 8px;
      border-radius: 999px;
      background: var(--surface);
      border: 1px solid var(--border);
      color: var(--accent);
    }}
    .promo-official {{
      font-size: 0.78rem;
      font-weight: 700;
      padding: 4px 10px;
      border-radius: 999px;
      border: 1px solid var(--accent);
      color: var(--accent);
      background: var(--surface);
      text-decoration: none;
      white-space: nowrap;
    }}
    .promo-official:hover {{
      background: var(--accent);
      color: #fff;
    }}
    .promo-pills {{
      display: flex;
      flex-wrap: wrap;
      gap: 6px;
    }}
    .promo-pill {{
      border: 1px solid var(--border);
      background: var(--surface);
      color: var(--text);
      padding: 5px 10px;
      border-radius: 999px;
      font-size: 0.8rem;
      font-weight: 600;
      cursor: pointer;
      white-space: nowrap;
      flex-shrink: 0;
      transition: all 0.14s ease;
    }}
    .promo-pill:hover {{
      border-color: var(--accent);
      color: var(--accent);
    }}
    .promo-pill.active {{
      background: var(--accent);
      border-color: var(--accent);
      color: #fff;
    }}
    .promo-pill .pcnt {{
      opacity: 0.75;
      font-size: 0.73rem;
      margin-left: 3px;
    }}
    @media (max-width: 680px) {{
      .promo-pills {{
        flex-wrap: nowrap;
        overflow-x: auto;
        -webkit-overflow-scrolling: touch;
        scrollbar-width: none;
        padding-bottom: 2px;
      }}
      .promo-pills::-webkit-scrollbar {{ display: none; }}
    }}
    header {{
      background: var(--surface);
      border: 1px solid var(--border);
      border-radius: var(--radius);
      padding: 18px 20px;
      box-shadow: var(--shadow);
      margin-bottom: 12px;
    }}
    .hero-top {{
      display: flex;
      flex-wrap: wrap;
      justify-content: space-between;
      align-items: flex-start;
      gap: 10px;
    }}
    h1 {{
      margin: 0;
      font-size: 1.32rem;
      letter-spacing: -0.01em;
    }}
    .meta {{
      font-size: 0.84rem;
      color: var(--muted);
      margin-top: 4px;
    }}
    .pill-badge {{
      display: inline-flex;
      align-items: center;
      gap: 6px;
      font-size: 0.77rem;
      padding: 5px 10px;
      border-radius: 999px;
      background: var(--surface-2);
      border: 1px solid var(--border);
      color: var(--muted);
      white-space: nowrap;
    }}
    .store-bar {{
      display: flex;
      flex-wrap: wrap;
      gap: 8px;
      margin-top: 14px;
    }}
    .store-btn {{
      border: 1px solid var(--border);
      background: var(--surface-2);
      color: var(--text);
      padding: 7px 14px;
      border-radius: 999px;
      font-size: 0.88rem;
      font-weight: 600;
      cursor: pointer;
      white-space: nowrap;
      flex-shrink: 0;
      transition: all 0.15s ease;
    }}
    .store-btn:hover {{
      transform: translateY(-1px);
      border-color: var(--accent);
    }}
    .store-btn.active {{
      background: var(--accent);
      border-color: var(--accent);
      color: #fff;
      box-shadow: 0 3px 10px rgba(0, 0, 0, 0.14);
    }}
    /* Heat flow & keyword share panel */
    .heat-panel {{
      background: var(--surface);
      border: 1px solid var(--border);
      border-radius: var(--radius);
      padding: 14px 16px;
      box-shadow: var(--shadow);
      margin-bottom: 12px;
    }}
    .heat-head {{
      display: flex;
      justify-content: space-between;
      align-items: center;
      gap: 10px;
      flex-wrap: wrap;
    }}
    .heat-title {{
      font-size: 0.96rem;
      font-weight: 800;
      display: flex;
      align-items: center;
      gap: 8px;
    }}
    .heat-sub {{
      font-size: 0.78rem;
      color: var(--muted);
      font-weight: 500;
    }}
    .heat-toggle {{
      border: 1px solid var(--border);
      background: var(--surface-2);
      color: var(--muted);
      padding: 4px 10px;
      border-radius: 8px;
      font-size: 0.78rem;
      font-weight: 600;
      cursor: pointer;
    }}
    .heat-body {{
      margin-top: 12px;
      display: grid;
      grid-template-columns: minmax(0, 1.35fr) minmax(0, 1fr);
      gap: 14px;
      align-items: stretch;
    }}
    .heat-body.collapsed {{ display: none; }}
    .flow-box, .kw-box {{
      background: var(--surface-2);
      border: 1px solid var(--border);
      border-radius: 12px;
      padding: 12px;
      display: flex;
      flex-direction: column;
      gap: 8px;
    }}
    .box-label {{
      font-size: 0.78rem;
      font-weight: 700;
      color: var(--muted);
      display: flex;
      justify-content: space-between;
      align-items: center;
    }}
    .flow-svg-wrap {{
      width: 100%;
      overflow-x: auto;
    }}
    .flow-svg {{
      width: 100%;
      min-width: 340px;
      height: auto;
      display: block;
    }}
    .flow-ribbon {{
      transition: opacity 0.16s ease;
      cursor: pointer;
    }}
    .flow-node {{
      cursor: pointer;
      transition: opacity 0.16s ease;
    }}
    .flow-info {{
      font-size: 0.78rem;
      color: var(--muted);
      min-height: 20px;
      padding: 4px 8px;
      border-radius: 8px;
      background: var(--surface);
      border: 1px solid var(--border);
    }}
    .kw-grid {{
      display: grid;
      grid-template-columns: repeat(2, minmax(0, 1fr));
      gap: 8px;
    }}
    .kw-tile {{
      border: 1px solid var(--border);
      border-radius: 10px;
      padding: 9px 10px;
      cursor: pointer;
      text-align: left;
      background: var(--surface);
      color: var(--text);
      transition: transform 0.12s ease, border-color 0.12s ease;
      display: flex;
      flex-direction: column;
      gap: 4px;
    }}
    .kw-tile:hover {{
      transform: translateY(-1px);
      border-color: var(--accent);
    }}
    .kw-tile.active {{
      border-color: var(--accent);
      box-shadow: 0 0 0 1px var(--accent);
    }}
    .kw-top {{
      display: flex;
      justify-content: space-between;
      align-items: baseline;
      gap: 6px;
      font-size: 0.84rem;
      font-weight: 700;
    }}
    .kw-share {{
      font-size: 0.8rem;
      font-weight: 800;
    }}
    .kw-bar-bg {{
      height: 5px;
      border-radius: 999px;
      background: var(--border);
      overflow: hidden;
    }}
    .kw-bar-fill {{
      height: 100%;
      border-radius: 999px;
    }}
    .kw-meta {{
      font-size: 0.73rem;
      color: var(--muted);
      display: flex;
      justify-content: space-between;
    }}
    .heat-legend {{
      display: flex;
      align-items: center;
      gap: 6px;
      font-size: 0.72rem;
      color: var(--muted);
      margin-top: auto;
      padding-top: 2px;
    }}
    .legend-grad {{
      height: 6px;
      width: 72px;
      border-radius: 999px;
      background: linear-gradient(90deg, #3b82f6, #f59e0b, #ef4444);
    }}
    .kw-active-chip {{
      border: 1px solid var(--accent);
      background: rgba(239, 68, 68, 0.12);
      color: var(--danger);
      padding: 5px 11px;
      border-radius: 999px;
      font-size: 0.8rem;
      font-weight: 700;
      cursor: pointer;
    }}
    /* Brand Unit Comparison Board */
    .cmp-board {{
      background: var(--surface);
      border: 1px solid var(--border);
      border-radius: var(--radius);
      padding: 16px;
      box-shadow: var(--shadow);
      display: flex;
      flex-direction: column;
      gap: 12px;
    }}
    .cmp-groups {{
      display: flex;
      flex-wrap: wrap;
      gap: 6px;
      margin-bottom: 4px;
    }}
    .cmp-grp-btn {{
      border: 1px solid var(--border);
      background: var(--surface-2);
      color: var(--muted);
      padding: 5px 12px;
      border-radius: 8px;
      font-size: 0.8rem;
      font-weight: 700;
      cursor: pointer;
    }}
    .cmp-grp-btn.active {{
      border-color: var(--accent);
      color: var(--accent);
      background: rgba(37, 99, 235, 0.1);
    }}
    .cmp-presets {{
      display: flex;
      flex-wrap: wrap;
      gap: 6px;
    }}
    .cmp-preset-btn {{
      border: 1px solid var(--border);
      background: var(--surface-2);
      color: var(--text);
      padding: 6px 11px;
      border-radius: 999px;
      font-size: 0.82rem;
      font-weight: 600;
      cursor: pointer;
    }}
    .cmp-preset-btn.active {{
      background: var(--accent);
      border-color: var(--accent);
      color: #fff;
    }}
    .cmp-toolbar {{
      display: flex;
      flex-wrap: wrap;
      justify-content: space-between;
      align-items: center;
      gap: 10px;
      padding-top: 4px;
      border-top: 1px dashed var(--border);
    }}
    .cmp-scope-group, .cmp-unit-group {{
      display: flex;
      flex-wrap: wrap;
      gap: 6px;
      align-items: center;
    }}
    .cmp-sub-select {{
      padding: 6px 10px;
      border-radius: 8px;
      border: 1px solid var(--border);
      background: var(--surface-2);
      color: var(--text);
      font-size: 0.83rem;
      max-width: 240px;
    }}
    .cmp-list {{
      display: flex;
      flex-direction: column;
      gap: 8px;
    }}
    .cmp-row {{
      border: 1px solid var(--border);
      background: var(--surface-2);
      border-radius: 11px;
      padding: 11px 13px;
      display: grid;
      grid-template-columns: 34px minmax(0, 1fr) auto;
      gap: 10px;
      align-items: center;
    }}
    .cmp-row.best {{
      border-color: var(--success);
      background: rgba(5, 150, 105, 0.07);
    }}
    .cmp-rank {{
      font-weight: 800;
      font-size: 0.92rem;
      color: var(--muted);
      text-align: center;
    }}
    .cmp-row.best .cmp-rank {{
      color: var(--success);
    }}
    .cmp-main {{
      display: flex;
      flex-direction: column;
      gap: 4px;
      min-width: 0;
    }}
    .cmp-name-line {{
      display: flex;
      flex-wrap: wrap;
      align-items: center;
      gap: 6px;
      font-size: 0.9rem;
      font-weight: 700;
    }}
    .cmp-brand-badge {{
      font-size: 0.74rem;
      font-weight: 700;
      padding: 1px 7px;
      border-radius: 5px;
      background: var(--surface);
      border: 1px solid var(--border);
      color: var(--accent);
    }}
    .cmp-bar-wrap {{
      display: flex;
      align-items: center;
      gap: 8px;
    }}
    .cmp-bar-track {{
      flex: 1;
      height: 7px;
      border-radius: 999px;
      background: var(--border);
      overflow: hidden;
      max-width: 280px;
    }}
    .cmp-bar-fill {{
      height: 100%;
      border-radius: 999px;
    }}
    .cmp-diff {{
      font-size: 0.76rem;
      font-weight: 700;
      white-space: nowrap;
    }}
    .cmp-meta {{
      font-size: 0.77rem;
      color: var(--muted);
    }}
    .cmp-right {{
      text-align: right;
      display: flex;
      flex-direction: column;
      align-items: flex-end;
      gap: 4px;
    }}
    .cmp-unit-price {{
      font-size: 1.05rem;
      font-weight: 800;
      color: var(--accent);
      white-space: nowrap;
    }}
    .cmp-row.best .cmp-unit-price {{
      color: var(--success);
    }}
    .cmp-store-pill {{
      font-size: 0.74rem;
      font-weight: 700;
      padding: 2px 7px;
      border-radius: 6px;
      background: var(--surface);
      border: 1px solid var(--border);
      color: var(--text);
    }}
    .cmp-add-btn {{
      padding: 4px 9px;
      border-radius: 7px;
      border: 1px solid var(--border);
      background: var(--surface);
      color: var(--text);
      font-size: 0.75rem;
      font-weight: 700;
      cursor: pointer;
    }}
    .cmp-add-btn.added {{
      background: var(--accent);
      border-color: var(--accent);
      color: #fff;
    }}
    .hktv-link {{
      padding: 4px 8px;
      border-radius: 7px;
      border: 1px solid #65a30d;
      background: rgba(101, 163, 13, 0.1);
      color: #4d7c0f;
      font-size: 0.74rem;
      font-weight: 700;
      text-decoration: none;
      white-space: nowrap;
      cursor: pointer;
    }}
    @media (prefers-color-scheme: dark) {{
      .hktv-link {{
        color: #a3e635;
        border-color: #65a30d;
      }}
    }}
    .hktv-link:hover {{
      background: #65a30d;
      color: #fff;
    }}
    .hktv-box {{
      background: var(--surface-2);
      border: 1px dashed #65a30d;
      border-radius: 12px;
      padding: 11px 13px;
      display: flex;
      flex-direction: column;
      gap: 9px;
    }}
    .hktv-step-row {{
      display: flex;
      flex-wrap: wrap;
      justify-content: space-between;
      align-items: center;
      gap: 8px;
      font-size: 0.83rem;
    }}
    .hktv-form {{
      display: flex;
      flex-wrap: wrap;
      align-items: center;
      gap: 7px;
    }}
    .hktv-form input {{
      padding: 6px 9px;
      border-radius: 8px;
      border: 1px solid var(--border);
      background: var(--surface);
      color: var(--text);
      font-size: 0.83rem;
    }}
    .hktv-preview {{
      font-size: 0.82rem;
      font-weight: 800;
      color: #65a30d;
      min-width: 110px;
    }}
    .cmp-row.hktv-custom {{
      border: 1.5px solid #65a30d;
      background: rgba(101, 163, 13, 0.09);
    }}
    .cmp-row.hktv-custom .cmp-brand-badge {{
      border-color: #65a30d;
      color: #4d7c0f;
    }}
    @media (prefers-color-scheme: dark) {{
      .cmp-row.hktv-custom .cmp-brand-badge {{
        color: #a3e635;
      }}
    }}
    .hktv-ceiling {{
      font-size: 0.79rem;
      color: var(--text);
      background: var(--surface);
      border: 1px solid var(--border);
      border-radius: 8px;
      padding: 6px 10px;
      display: flex;
      flex-wrap: wrap;
      justify-content: space-between;
      gap: 6px;
    }}
    .hktv-tip {{
      color: var(--muted);
      font-size: 0.75rem;
    }}
    .brand-jump-box {{
      background: var(--surface-2);
      border: 1px solid var(--border);
      border-radius: 10px;
      padding: 8px 11px;
      display: flex;
      flex-direction: column;
      gap: 7px;
    }}
    .brand-jump-head {{
      display: flex;
      flex-wrap: wrap;
      justify-content: space-between;
      align-items: center;
      gap: 6px;
      font-size: 0.79rem;
      color: var(--muted);
    }}
    .brand-jump-pills {{
      display: flex;
      flex-wrap: wrap;
      gap: 6px;
    }}
    .brand-jump-btn {{
      border: 1px solid var(--border);
      background: var(--surface);
      color: var(--text);
      padding: 4px 10px;
      border-radius: 999px;
      font-size: 0.78rem;
      font-weight: 600;
      cursor: pointer;
      white-space: nowrap;
      flex-shrink: 0;
      transition: all 0.14s ease;
    }}
    .brand-jump-btn:hover {{
      border-color: var(--accent);
      color: var(--accent);
    }}
    .brand-jump-btn.active {{
      background: var(--accent);
      border-color: var(--accent);
      color: #fff;
    }}
    .brand-jump-btn .rk {{
      opacity: 0.75;
      font-size: 0.73rem;
      margin-left: 3px;
    }}
    @keyframes cmpFlash {{
      0% {{ box-shadow: 0 0 0 0 rgba(37, 99, 235, 0.7); transform: scale(1.015); }}
      50% {{ box-shadow: 0 0 0 7px rgba(37, 99, 235, 0.18); transform: scale(1.005); }}
      100% {{ box-shadow: 0 0 0 2px var(--accent); transform: scale(1); }}
    }}
    .cmp-row.brand-hl {{
      border-color: var(--accent);
      box-shadow: 0 0 0 2px var(--accent);
      background: rgba(37, 99, 235, 0.08);
    }}
    .cmp-row.brand-flash {{
      animation: cmpFlash 0.75s ease;
    }}
    @media (max-width: 680px) {{
      .brand-jump-pills {{
        flex-wrap: nowrap;
        overflow-x: auto;
        -webkit-overflow-scrolling: touch;
        scrollbar-width: none;
        padding-bottom: 2px;
      }}
      .brand-jump-pills::-webkit-scrollbar {{ display: none; }}
      .cmp-row {{
        grid-template-columns: 26px minmax(0, 1fr);
      }}
      .cmp-right {{
        grid-column: 2;
        flex-direction: row;
        flex-wrap: wrap;
        align-items: center;
        justify-content: space-between;
        text-align: left;
      }}
    }}
    @media (max-width: 820px) {{
      .heat-body {{
        grid-template-columns: 1fr;
      }}
    }}
    .controls {{
      background: var(--surface);
      border: 1px solid var(--border);
      border-radius: var(--radius);
      padding: 14px;
      box-shadow: var(--shadow);
      margin-bottom: 14px;
    }}
    .tabs {{
      display: flex;
      flex-wrap: wrap;
      gap: 6px;
      margin-bottom: 12px;
    }}
    .tab-btn {{
      border: 1px solid var(--border);
      background: var(--surface-2);
      color: var(--text);
      padding: 7px 12px;
      border-radius: 10px;
      font-size: 0.85rem;
      font-weight: 600;
      cursor: pointer;
      white-space: nowrap;
      flex-shrink: 0;
    }}
    .tab-btn.active {{
      background: var(--accent);
      border-color: var(--accent);
      color: #fff;
    }}
    .tab-btn .cnt {{
      opacity: 0.8;
      font-size: 0.77rem;
      margin-left: 4px;
    }}
    .filter-row {{
      display: flex;
      flex-wrap: wrap;
      gap: 8px;
    }}
    .filter-row input {{
      flex: 2;
      min-width: 210px;
      padding: 9px 12px;
      border-radius: 10px;
      border: 1px solid var(--border);
      background: var(--surface-2);
      color: var(--text);
      font-size: 0.89rem;
    }}
    .filter-row select {{
      flex: 1;
      min-width: 145px;
      padding: 9px 10px;
      border-radius: 10px;
      border: 1px solid var(--border);
      background: var(--surface-2);
      color: var(--text);
      font-size: 0.87rem;
    }}
    .chips-row {{
      display: flex;
      flex-wrap: wrap;
      align-items: center;
      gap: 8px;
      margin-top: 10px;
    }}
    .chip {{
      border: 1px solid var(--border);
      background: var(--surface-2);
      color: var(--muted);
      padding: 5px 11px;
      border-radius: 999px;
      font-size: 0.8rem;
      font-weight: 600;
      cursor: pointer;
      user-select: none;
    }}
    .chip.on {{
      background: rgba(37, 99, 235, 0.14);
      border-color: var(--accent);
      color: var(--accent);
    }}
    .tab-desc {{
      font-size: 0.82rem;
      color: var(--muted);
      margin: 10px 0 0;
    }}
    .cards {{
      display: grid;
      grid-template-columns: repeat(auto-fill, minmax(320px, 1fr));
      gap: 12px;
    }}
    .card {{
      background: var(--surface);
      border: 1px solid var(--border);
      border-radius: var(--radius);
      padding: 15px;
      box-shadow: var(--shadow);
      display: flex;
      flex-direction: column;
      justify-content: space-between;
      gap: 10px;
    }}
    .card.in-cart {{
      border-color: var(--accent);
      box-shadow: 0 0 0 1px var(--accent), var(--shadow);
    }}
    .card-top {{
      display: flex;
      justify-content: space-between;
      align-items: flex-start;
      gap: 8px;
    }}
    .cat-tag {{
      font-size: 0.74rem;
      color: var(--muted);
      background: var(--surface-2);
      padding: 2px 8px;
      border-radius: 6px;
      border: 1px solid var(--border);
    }}
    .rank-num {{
      font-size: 0.76rem;
      font-weight: 700;
      color: var(--muted);
    }}
    .prod-name {{
      font-size: 0.97rem;
      font-weight: 700;
      margin: 5px 0 0;
    }}
    .price-block {{
      display: flex;
      flex-direction: column;
      gap: 4px;
    }}
    .price-row {{
      display: flex;
      align-items: baseline;
      flex-wrap: wrap;
      gap: 7px;
    }}
    .eff-price {{
      font-size: 1.38rem;
      font-weight: 800;
      color: var(--accent);
    }}
    .eff-prefix {{
      font-size: 0.78rem;
      font-weight: 700;
      color: var(--muted);
    }}
    .shelf-price {{
      font-size: 0.84rem;
      color: var(--muted);
      text-decoration: line-through;
    }}
    .bundle-row {{
      display: flex;
      flex-wrap: wrap;
      gap: 6px;
      align-items: center;
    }}
    .bundle-req {{
      font-size: 0.78rem;
      font-weight: 700;
      padding: 2px 8px;
      border-radius: 6px;
      background: rgba(5, 150, 105, 0.13);
      color: var(--success);
    }}
    .offer-pill {{
      font-size: 0.77rem;
      font-weight: 600;
      padding: 2px 8px;
      border-radius: 6px;
      background: rgba(217, 119, 6, 0.14);
      color: var(--warn);
    }}
    .reasons {{
      display: flex;
      flex-direction: column;
      gap: 4px;
      font-size: 0.82rem;
      border-top: 1px dashed var(--border);
      padding-top: 8px;
    }}
    .reason-line {{
      display: flex;
      align-items: center;
      gap: 6px;
    }}
    .r-hist {{ color: var(--danger); font-weight: 600; }}
    .r-comp {{ color: var(--success); font-weight: 600; }}
    .r-unit {{ color: var(--purple); }}
    .r-fake {{ color: var(--warn); font-weight: 600; }}
    .compare-bar {{
      display: flex;
      flex-wrap: wrap;
      gap: 5px;
      font-size: 0.75rem;
      padding-top: 4px;
    }}
    .cmp-pill {{
      padding: 2px 7px;
      border-radius: 6px;
      background: var(--surface-2);
      border: 1px solid var(--border);
      color: var(--muted);
    }}
    .cmp-pill.self {{
      border-color: var(--accent);
      color: var(--accent);
      font-weight: 700;
    }}
    .card-actions {{
      display: flex;
      justify-content: space-between;
      align-items: center;
      gap: 8px;
      padding-top: 6px;
      border-top: 1px solid var(--border);
    }}
    .cart-btn {{
      flex: 1;
      padding: 7px 10px;
      border-radius: 9px;
      border: 1px solid var(--border);
      background: var(--surface-2);
      color: var(--text);
      font-size: 0.82rem;
      font-weight: 700;
      cursor: pointer;
    }}
    .cart-btn.added {{
      background: var(--accent);
      border-color: var(--accent);
      color: #fff;
    }}
    .empty {{
      background: var(--surface);
      border: 1px solid var(--border);
      border-radius: var(--radius);
      padding: 36px 16px;
      text-align: center;
      color: var(--muted);
    }}
    .empty button {{
      margin-top: 12px;
      padding: 8px 14px;
      border-radius: 9px;
      border: 1px solid var(--accent);
      background: var(--accent);
      color: #fff;
      font-weight: 700;
      cursor: pointer;
    }}
    .search-hint {{
      margin-bottom: 10px;
      font-size: 0.84rem;
      color: var(--muted);
      display: flex;
      justify-content: space-between;
      align-items: center;
      flex-wrap: wrap;
      gap: 8px;
    }}
    .link-btn {{
      border: none;
      background: none;
      color: var(--accent);
      font-weight: 700;
      cursor: pointer;
      padding: 0;
      font-size: 0.84rem;
      text-decoration: underline;
    }}
    /* Floating shopping list bar */
    .cart-dock {{
      position: fixed;
      left: 0;
      right: 0;
      bottom: 0;
      background: var(--surface);
      border-top: 1px solid var(--border);
      box-shadow: 0 -4px 20px rgba(0, 0, 0, 0.14);
      padding: 10px 14px;
      z-index: 50;
      display: none;
    }}
    .cart-dock.show {{ display: block; }}
    .cart-dock-inner {{
      max-width: 1120px;
      margin: 0 auto;
      display: flex;
      justify-content: space-between;
      align-items: center;
      gap: 10px;
      flex-wrap: wrap;
    }}
    .cart-summary {{
      font-size: 0.9rem;
      font-weight: 700;
    }}
    .cart-summary .save-hl {{
      color: var(--success);
      margin-left: 6px;
    }}
    .dock-btns {{
      display: flex;
      gap: 8px;
    }}
    .btn-primary {{
      padding: 8px 14px;
      border-radius: 9px;
      border: none;
      background: var(--accent);
      color: #fff;
      font-weight: 700;
      font-size: 0.85rem;
      cursor: pointer;
    }}
    .btn-ghost {{
      padding: 8px 12px;
      border-radius: 9px;
      border: 1px solid var(--border);
      background: var(--surface-2);
      color: var(--text);
      font-weight: 600;
      font-size: 0.85rem;
      cursor: pointer;
    }}
    /* Modal */
    .modal-bg {{
      position: fixed;
      inset: 0;
      background: rgba(0, 0, 0, 0.55);
      display: none;
      align-items: center;
      justify-content: center;
      padding: 16px;
      z-index: 100;
    }}
    .modal-bg.open {{ display: flex; }}
    .modal {{
      background: var(--surface);
      border: 1px solid var(--border);
      border-radius: 16px;
      width: 100%;
      max-width: 560px;
      max-height: 82vh;
      display: flex;
      flex-direction: column;
      overflow: hidden;
      box-shadow: 0 12px 40px rgba(0, 0, 0, 0.35);
    }}
    .modal-head {{
      padding: 14px 18px;
      border-bottom: 1px solid var(--border);
      display: flex;
      justify-content: space-between;
      align-items: center;
    }}
    .modal-head h2 {{
      margin: 0;
      font-size: 1.05rem;
    }}
    .modal-body {{
      padding: 14px 18px;
      overflow-y: auto;
      display: flex;
      flex-direction: column;
      gap: 10px;
    }}
    .modal-item {{
      display: flex;
      justify-content: space-between;
      align-items: flex-start;
      gap: 10px;
      padding-bottom: 10px;
      border-bottom: 1px dashed var(--border);
      font-size: 0.86rem;
    }}
    .modal-foot {{
      padding: 12px 18px;
      border-top: 1px solid var(--border);
      display: flex;
      justify-content: space-between;
      align-items: center;
      gap: 8px;
      flex-wrap: wrap;
    }}
    footer {{
      margin-top: 28px;
      text-align: center;
      font-size: 0.8rem;
      color: var(--muted);
    }}
    /* Mobile horizontal scroll for store & tab bars */
    @media (max-width: 680px) {{
      .store-bar, .tabs {{
        flex-wrap: nowrap;
        overflow-x: auto;
        -webkit-overflow-scrolling: touch;
        scrollbar-width: none;
        padding-bottom: 4px;
      }}
      .store-bar::-webkit-scrollbar, .tabs::-webkit-scrollbar {{
        display: none;
      }}
      .cards {{
        grid-template-columns: 1fr;
      }}
    }}
  </style>
</head>
<body>
  <div class="wrap">
    <section class="promo-banner" id="promo-banner"></section>

    <header>
      <div class="hero-top">
        <div>
          <h1 id="page-title">🛒 香港樓下超市每日必買精選</h1>
          <div class="meta" id="page-meta">載入中…</div>
        </div>
        <div class="pill-badge" id="hist-badge">🕰️ 零儲存即時分析</div>
      </div>
      <div class="store-bar" id="store-bar"></div>
    </header>

    <section class="heat-panel" id="heat-panel">
      <div class="heat-head">
        <div class="heat-title">
          🔥 今日優惠熱度流向 &amp; 關鍵字佔比
          <span class="heat-sub" id="heat-sub"></span>
        </div>
        <button class="heat-toggle" id="btn-toggle-heat" type="button">收合熱度圖</button>
      </div>
      <div class="heat-body" id="heat-body">
        <div class="flow-box">
          <div class="box-label">
            <span>促銷 Tag 熱度流向 → 熱門關鍵字（點擊即篩選）</span>
            <span>線寬 = 佔比</span>
          </div>
          <div class="flow-svg-wrap" id="flow-svg-wrap"></div>
          <div class="flow-info" id="flow-info">💡 滑鼠移到或點擊任何 Tag／流向／關鍵字，即可查看詳細佔比並即時篩選下方貨品。</div>
        </div>
        <div class="kw-box">
          <div class="box-label">
            <span>🌡️ 關鍵字熱度矩陣（佔比 % &amp; 平均跌幅）</span>
            <span>點擊篩選</span>
          </div>
          <div class="kw-grid" id="kw-grid"></div>
          <div class="heat-legend">
            <span>熱度（平均跌幅）：低</span>
            <span class="legend-grad"></span>
            <span>高（深紅最猛）</span>
          </div>
        </div>
      </div>
    </section>

    <section class="controls">
      <div class="tabs" id="tab-bar"></div>
      <div class="filter-row">
        <input type="search" id="search-input" placeholder="🔍 搜尋貨品、品牌或優惠（支援全店即時查價，例：可樂、紙巾、咖啡）…" />
        <select id="cat-select">
          <option value="">全部分類</option>
        </select>
        <select id="sort-select">
          <option value="default">排序：預設推薦</option>
          <option value="saving">排序：慳最多錢 ($)</option>
          <option value="discount">排序：跌幅最大 (%)</option>
          <option value="price_asc">排序：折實價低至高</option>
          <option value="unit_asc">排序：單位價最平</option>
        </select>
      </div>
      <div class="chips-row" id="chips-row">
        <button class="chip" id="chip-single" type="button">只睇單買即減（唔使買多件）</button>
        <button class="chip" id="chip-no-alcohol" type="button">隱藏酒類</button>
        <button class="chip" id="chip-no-baby-pet" type="button">隱藏嬰兒／寵物</button>
        <button class="kw-active-chip" id="chip-kw-clear" type="button" style="display:none;"></button>
      </div>
      <p class="tab-desc" id="tab-desc"></p>
    </section>

    <div class="search-hint" id="search-hint" style="display:none;"></div>
    <main id="cards-container"></main>

    <footer>
      資料來源：香港消委會「網上價格一覽通」開放數據（<code>pricewatch.json</code>）及香港政府 <code>data.gov.hk</code> 歷史檔案 API。<br />
      純靜態每日自動生成，無需資料庫或租用伺服器。實際售價及優惠以商戶門市／網店為準。
    </footer>
  </div>

  <!-- Floating shopping list dock -->
  <div class="cart-dock" id="cart-dock">
    <div class="cart-dock-inner">
      <div class="cart-summary" id="cart-summary"></div>
      <div class="dock-btns">
        <button class="btn-primary" id="btn-open-modal" type="button">📋 檢視／複製清單</button>
        <button class="btn-ghost" id="btn-clear-cart" type="button">清空</button>
      </div>
    </div>
  </div>

  <!-- Shopping list modal -->
  <div class="modal-bg" id="cart-modal">
    <div class="modal">
      <div class="modal-head">
        <h2>🛒 今日掃貨清單</h2>
        <button class="btn-ghost" id="btn-close-modal" type="button">關閉</button>
      </div>
      <div class="modal-body" id="modal-body"></div>
      <div class="modal-foot">
        <div id="modal-total" style="font-weight:700;font-size:0.88rem;"></div>
        <button class="btn-primary" id="btn-copy-cart" type="button">📋 一鍵複製清單（WhatsApp / Notes）</button>
      </div>
    </div>
  </div>

  <script id="digest-data" type="application/json">{safe_json}</script>
  <script>
    const DATA = JSON.parse(document.getElementById("digest-data").textContent);

    const TAB_META = [
      {{ id: "overall", label: "⭐ 必掃總精選", desc: "綜合 #3 歷史低價、#4 贏第二平超市差距、#5 單位性價比與多買優惠折實價選出（已去重並剔除假減價）。" }},
      {{ id: "hist_low", label: "🔥 破歷史低價", desc: "折實價低於或等於過去歷史抽樣最低價，且比平時中位價平至少 10%。" }},
      {{ id: "unique", label: "🏆 獨市最平", desc: "同全場「第二平」競爭超市比較仍明顯平一截，值得專登去呢間掃貨。" }},
      {{ id: "unit", label: "⚖️ 單位性價比王", desc: "自動換算每卷／每100抽／每100張／每100ml／每100g 單價，同類排第 1 名。" }},
      {{ id: "compare", label: "📊 同類牌子比價", desc: "按相同單位（1. 卷數 2. ml/g 3. 抽／張 等）將不同牌子由最抵排到最貴，一目了然搵出邊個牌子＋邊間超市最平！" }},
      {{ id: "bogo", label: "🎁 買一送一／贈品", desc: "包含買 1 送 1、買 2 送 1、第 2 件 $1 及各類贈品特惠。" }},
      {{ id: "fake", label: "⚠️ 防伏假減價", desc: "標有促銷優惠，但折實價仍 ≥ 過去歷史中位價嘅貨品，買之前記得睇清楚！" }},
      {{ id: "all", label: "🔎 全店查價", desc: "即時搜尋該超市全部收錄貨品（含各店比價、多件裝折實價及歷史中位價）。" }}
    ];

    const COMPARE_GROUPS = [
      {{ id: "paper_clean", label: "🧻 紙品清潔" }},
      {{ id: "personal", label: "🧼 個人護理" }},
      {{ id: "breakfast_drink", label: "☕ 早餐飲品" }},
      {{ id: "grocery", label: "🍚 糧油零食" }},
    ];

    const COMPARE_PRESETS = [
      // 🧻 紙品清潔
      {{ id: "toilet_paper", grp: "paper_clean", label: "🧻 廁紙 (卷)", matchField: "cat3", matchVal: "衛生紙 / 廁紙", defaultUnit: "卷" }},
      {{ id: "kitchen_paper", grp: "paper_clean", label: "🧻 廚房紙 (卷/張)", matchField: "cat3", matchVal: "廚房萬用紙", defaultUnit: "卷" }},
      {{ id: "soft_tissue", grp: "paper_clean", label: "🤧 軟抽面紙 (抽)", matchField: "cat3", matchVal: "軟抽面紙", defaultUnit: "100抽" }},
      {{ id: "box_tissue", grp: "paper_clean", label: "📦 盒裝面紙 (抽/盒)", matchField: "cat3", matchVal: "盒裝面紙", defaultUnit: "" }},
      {{ id: "hand_towel", grp: "paper_clean", label: "🖐️ 抹手紙 (張)", matchField: "cat3", matchVal: "抹手紙", defaultUnit: "100張" }},
      {{ id: "laundry_liq", grp: "paper_clean", label: "🧺 洗衣液 (ml)", matchField: "cat3", matchVal: "洗衣液", defaultUnit: "100ml/g" }},
      {{ id: "laundry_pod", grp: "paper_clean", label: "🟣 洗衣珠 (粒)", matchField: "cat3", matchVal: "洗衣珠 / 洗衣膠囊", defaultUnit: "個" }},
      {{ id: "dishwash", grp: "paper_clean", label: "🫧 洗潔精 (ml)", matchField: "cat3", matchVal: "洗潔精", defaultUnit: "100ml/g" }},
      {{ id: "softener", grp: "paper_clean", label: "🌸 柔順劑 (ml)", matchField: "cat3", matchVal: "柔順劑", defaultUnit: "100ml/g" }},

      // 🧼 個人護理
      {{ id: "body_wash", grp: "personal", label: "🧼 沐浴露 (ml)", matchField: "cat3", matchVal: "沐浴露", defaultUnit: "100ml/g" }},
      {{ id: "shampoo", grp: "personal", label: "🧴 洗頭水 (ml)", matchField: "cat3", matchVal: "洗髮乳 / 洗髮露 / 洗髮水 / 洗頭水", defaultUnit: "100ml/g" }},
      {{ id: "toothpaste", grp: "personal", label: "🪥 牙膏 (g)", matchField: "cat3", matchVal: "牙膏", defaultUnit: "100g" }},
      {{ id: "pad", grp: "personal", label: "🩹 衛生巾 (片)", matchField: "cat3", matchVal: "衛生巾", defaultUnit: "片" }},
      {{ id: "diaper", grp: "personal", label: "👶 紙尿片 (片)", matchField: "cat3", matchVal: "紙尿片", defaultUnit: "片" }},
      {{ id: "lotion", grp: "personal", label: "🧴 潤膚露 (ml)", matchField: "cat3", matchVal: "身體潤膚露/潤膚乳霜", defaultUnit: "100ml" }},

      // ☕ 早餐飲品
      {{ id: "instant_coffee", grp: "breakfast_drink", label: "☕ 純即溶咖啡 (g)", matchField: "cat3", matchVal: "即溶咖啡", excludeRe: "三合一|3合1|2合1|1\\\\+2|白咖啡", defaultUnit: "100g" }},
      {{ id: "coffee_3in1", grp: "breakfast_drink", label: "☕ 三合一／白咖啡 (g)", matchField: "cat3", matchVal: "即溶咖啡", includeRe: "三合一|3合1|2合1|1\\\\+2|白咖啡", defaultUnit: "100g" }},
      {{ id: "cornflakes", grp: "breakfast_drink", label: "🥣 粟米片／脆片 (g)", matchField: "cat3", matchVal: "粟米片 / 脆片 / 營養麥", defaultUnit: "100g" }},
      {{ id: "oats", grp: "breakfast_drink", label: "🌾 燕麥／麥片 (g)", matchField: "cat2", matchVal: "穀類早餐", includeRe: "麥片|燕麥", defaultUnit: "100g" }},
      {{ id: "milk_fresh", grp: "breakfast_drink", label: "🥛 鮮奶 (ml)", matchField: "cat3", matchVal: "低溫冷藏鮮奶/牛奶飲品", defaultUnit: "100ml" }},
      {{ id: "milk_uht", grp: "breakfast_drink", label: "🥛 保鮮奶 (ml)", matchField: "cat3", matchVal: "UHT常溫保鮮牛奶/牛奶飲品", defaultUnit: "100ml" }},
      {{ id: "tea_bag", grp: "breakfast_drink", label: "🍵 中西茶包 (g)", matchField: "cat2", matchVal: "咖啡 / 茶包 / 奶茶 / 鴛鴦", includeRe: "茶包", defaultUnit: "100g" }},
      {{ id: "soda", grp: "breakfast_drink", label: "🥤 罐裝汽水 (ml)", matchField: "pair", matchVal: "汽水||罐裝", defaultUnit: "100ml" }},
      {{ id: "beer", grp: "breakfast_drink", label: "🍺 罐裝啤酒 (ml)", matchField: "pair", matchVal: "啤酒||罐裝", defaultUnit: "100ml" }},
      {{ id: "water", grp: "breakfast_drink", label: "💧 礦泉水 (ml)", matchField: "cat3", matchVal: "礦泉水 / 深層地下水", defaultUnit: "100ml" }},
      {{ id: "soymilk", grp: "breakfast_drink", label: "🫘 豆奶／豆漿 (ml)", matchField: "cat3", matchVal: "豆奶 / 豆漿", defaultUnit: "100ml" }},

      // 🍚 糧油零食
      {{ id: "rice", grp: "grocery", label: "🍚 白米 (g)", matchField: "cat3", matchVal: "白米", defaultUnit: "100g" }},
      {{ id: "oil", grp: "grocery", label: "🫒 食油 (ml)", matchField: "cat2", matchVal: "食用油 / 煮食油", defaultUnit: "100ml" }},
      {{ id: "instant_noodle", grp: "grocery", label: "🍜 即食麵 (g)", matchField: "pair", matchVal: "即食麵 / 快熟粉||包裝", defaultUnit: "100g" }},
      {{ id: "pasta", grp: "grocery", label: "🍝 意大利粉 (g)", matchField: "cat3", matchVal: "長條意大利粉 (意大利麵)", defaultUnit: "100g" }},
      {{ id: "eggs", grp: "grocery", label: "🥚 雞蛋 (隻)", matchField: "cat3", matchVal: "雞蛋", defaultUnit: "隻" }},
      {{ id: "luncheon_meat", grp: "grocery", label: "🥫 午餐肉 (g)", matchField: "cat3", matchVal: "罐頭火腿豬肉/午餐肉", defaultUnit: "100g" }},
      {{ id: "tuna", grp: "grocery", label: "🐟 吞拿魚罐頭 (g)", matchField: "cat3", matchVal: "罐頭吞拿魚", defaultUnit: "100g" }},
      {{ id: "cheese", grp: "grocery", label: "🧀 芝士 (g)", matchField: "cat3", matchVal: "片裝芝士 / 碎芝士 / 硬芝士", defaultUnit: "100g" }},
      {{ id: "honey", grp: "grocery", label: "🍯 蜂蜜／蜜糖 (g)", matchField: "cat3", matchVal: "蜂蜜 / 蜜糖", defaultUnit: "100g" }},
      {{ id: "peanut_butter", grp: "grocery", label: "🥜 花生醬 (g)", matchField: "cat3", matchVal: "花生醬", defaultUnit: "100g" }},
      {{ id: "chips", grp: "grocery", label: "🥔 薯片／薯條 (g)", matchField: "cat3", matchVal: "薯片 / 薯條", defaultUnit: "100g" }},
      {{ id: "chocolate", grp: "grocery", label: "🍫 朱古力 (g)", matchField: "cat3", matchVal: "朱古力 / 巧克力", defaultUnit: "100g" }},
    ];

    const savedStore = localStorage.getItem("hk_pw_store");
    let currentStore = (savedStore && DATA.stores[savedStore]) ? savedStore : DATA.default_store;
    let currentTab = "overall";
    let searchQuery = "";
    let searchCatOnly = false;
    let selectedCat = "";
    let sortMode = "default";
    let activeKeyword = null; // {{ id, label }}
    let cmpGroupId = "paper_clean";
    let cmpPresetId = "toilet_paper";
    let cmpCustomPair = "";
    let cmpScope = "all_stores"; // "all_stores" | "current_store"
    let cmpUnitFilter = "";
    let cmpBestPerBrand = false;
    // 用戶手動輸入嘅 HKTVmall 原箱格價項目（按目前比價鍵分組，留存於 session）
    let hktvEntries = []; // [{{ id, boardKey, unitLabel, name, price, qtyDesc, unitPrice }}]
    let hktvDraftName = "";

    const prefs = JSON.parse(localStorage.getItem("hk_pw_prefs") || "{{}}");
    let onlySingleBuy = !!prefs.onlySingleBuy;
    let hideAlcohol = !!prefs.hideAlcohol;
    let hideBabyPet = !!prefs.hideBabyPet;
    let heatCollapsed = !!prefs.heatCollapsed;

    // Shopping list persisted in localStorage: key = store::code
    let cart = JSON.parse(localStorage.getItem("hk_pw_cart") || "{{}}");

    function savePrefs() {{
      localStorage.setItem("hk_pw_prefs", JSON.stringify({{ onlySingleBuy, hideAlcohol, hideBabyPet, heatCollapsed }}));
    }}

    function saveCart() {{
      localStorage.setItem("hk_pw_cart", JSON.stringify(cart));
      renderCartDock();
    }}

    function esc(s) {{
      return String(s ?? "")
        .replace(/&/g, "&amp;")
        .replace(/</g, "&lt;")
        .replace(/>/g, "&gt;")
        .replace(/"/g, "&quot;");
    }}

    function fmtMoney(v) {{
      const s = Number(v).toFixed(1);
      return "$" + (s.endsWith(".0") ? s.slice(0, -2) : s);
    }}

    function buildHktvSearchUrl(coreQuery, withCarton = true) {{
      let kw = String(coreQuery || "")
        .replace(/\\([^)]*\\)/g, " ")
        .replace(/\\//g, " ")
        .replace(/\\s+/g, " ")
        .trim();
      if (withCarton && kw && !kw.includes("原箱")) {{
        kw = kw + " 原箱";
      }}
      return "https://www.hktvmall.com/hktv/zh/search_a?keyword=" + encodeURIComponent(kw || "原箱");
    }}

    function shortCategoryTerm(boardLabel) {{
      // 取第一個核心品類詞，避免「粟米片／脆片」帶斜線影響 HKTVmall 搜尋命中率
      return String(boardLabel || "").split(/[／/]/)[0].trim();
    }}

    function buildCartonCeilingHint(bestPrice, unitLabel, boardLabel) {{
      if (!(bestPrice > 0) || !unitLabel) return "";
      const bl = boardLabel || "";
      let refs = [];
      if (unitLabel === "卷") {{
        refs = bl.includes("廚房") ? [["12卷", 12], ["24卷", 24]] : [["27卷", 27], ["36卷", 36]];
      }} else if (unitLabel === "100抽") {{
        refs = [["150抽×20包", 30], ["120抽×30包", 36]];
      }} else if (unitLabel === "100張") {{
        refs = [["250張×16包", 40], ["250張×20包", 50]];
      }} else if (unitLabel === "100ml" || unitLabel === "100ml/g") {{
        if (/汽水|啤酒|水|豆奶|鮮奶|保鮮奶|飲品/.test(bl)) {{
          refs = [["330ml×24罐", 79.2], ["250ml×24盒", 60]];
        }} else if (/食油/.test(bl)) {{
          refs = [["900ml×6支", 54], ["1L×6支", 60]];
        }} else {{
          refs = [["750ml×6支", 45], ["1L×6支", 60]];
        }}
      }} else if (unitLabel === "100g") {{
        if (/白米/.test(bl)) {{
          refs = [["5kg×2袋", 100], ["8kg×2袋", 160]];
        }} else {{
          refs = [["200g×6件", 12], ["500g×6件", 30]];
        }}
      }} else if (unitLabel === "片") {{
        refs = [["100片", 100], ["200片", 200]];
      }} else if (unitLabel === "個") {{
        refs = [["100粒", 100], ["150粒", 150]];
      }} else if (unitLabel === "隻") {{
        refs = [["30隻", 30]];
      }} else if (unitLabel === "盒") {{
        refs = [["15盒", 15], ["20盒", 20]];
      }}
      if (!refs.length) return "";
      const refStr = refs.map(([lbl, mult]) => `<b>${{lbl}} ≤ $${{(bestPrice * mult).toFixed(1)}}</b>`).join(" ｜ ");
      return `🎯 <b>原箱封頂價</b>（超市最平 $${{bestPrice.toFixed(2)}}/${{esc(unitLabel)}}）：${{refStr}}`;
    }}

    function getUnitInputMeta(unitLabel) {{
      if (unitLabel === "100ml" || unitLabel === "100ml/g") {{
        return {{ isPer100: true, singlePh: "單件 ml/g (例:750)", multPh: "箱內支/包數 (例:6)", unitWord: "ml/g" }};
      }}
      if (unitLabel === "100g") {{
        return {{ isPer100: true, singlePh: "單件克數 g (例:200)", multPh: "箱內件數 (例:6)", unitWord: "g" }};
      }}
      if (unitLabel === "100抽") {{
        return {{ isPer100: true, singlePh: "每包抽數 (例:150)", multPh: "箱內包數 (例:20)", unitWord: "抽" }};
      }}
      if (unitLabel === "100張") {{
        return {{ isPer100: true, singlePh: "每包張數 (例:250)", multPh: "箱內包數 (例:12)", unitWord: "張" }};
      }}
      const u = unitLabel || "件";
      return {{ isPer100: false, singlePh: `每條/包${{u}}數 (例:12)`, multPh: "箱內條/包數 (例:3)", unitWord: u }};
    }}

    function isRedundantBundleOffer(offerText, minQty) {{
      if (!offerText || minQty <= 1) return false;
      const t = offerText.replace(/\s+/g, "");
      return /^(?:買\d+件\$[\d.]+|\$[\d.]+任揀\d+件)$/.test(t);
    }}

    function fmtCartLinePrice(it) {{
      const qty = it.min_qty || 1;
      const eff = fmtMoney(it.effective_price);
      const tot = fmtMoney(it.bundle_total || it.effective_price);
      const off = (it.offer_text || "").trim();
      if (qty > 1) {{
        if (/買\d+件?送\d+件?/.test(off)) {{
          return `${{off.replace(/件/g, "")}}共${{tot}}（${{eff}}/件）`;
        }}
        const extra = (off && !isRedundantBundleOffer(off, qty)) ? `｜${{off}}` : "";
        return `買${{qty}}件共${{tot}}（${{eff}}/件）${{extra}}`;
      }}
      return off ? `${{eff}}（${{off}}）` : eff;
    }}

    function buildAllStoreItems(storeCode) {{
      const out = [];
      for (const row of DATA.catalog) {{
        const [code, brand, name, cat1, cat2, cat3, topic, unitLabel, storeMap] = row;
        const info = storeMap[storeCode];
        if (!info) continue;
        const [eff, shelf, minQty, offerText, unitPrice, histMed, flags] = info;
        const allPrices = Object.entries(storeMap)
          .map(([sc, arr]) => [sc, DATA.store_labels[sc] || sc, arr[0]])
          .sort((a, b) => a[2] - b[2] || (a[0] === storeCode ? -1 : 1));
        const others = allPrices.filter(p => p[0] !== storeCode);
        const s2 = others.length ? others[0] : null;
        const beatAmt = s2 ? Math.round((s2[2] - eff) * 100) / 100 : 0;
        const beatPct = (s2 && s2[2] > 0) ? (beatAmt / s2[2]) * 100 : 0;
        const vsHistPct = (histMed && histMed > 0) ? ((histMed - eff) / histMed) * 100 : 0;
        const offerDiscPct = shelf > 0 ? Math.max(0, ((shelf - eff) / shelf) * 100) : 0;
        const maxSaving = Math.max(0, beatAmt, histMed ? (histMed - eff) : 0, shelf - eff);

        out.push({{
          code, brand, name, cat1, cat2, cat3, topic,
          shelf_price: shelf,
          effective_price: eff,
          min_qty: minQty,
          bundle_total: Math.round(eff * minQty * 100) / 100,
          offer_text: offerText,
          offer_discount_pct: offerDiscPct,
          second_best_store: s2 ? s2[1] : null,
          second_best_price: s2 ? s2[2] : null,
          beat_second_amount: beatAmt,
          beat_second_pct: beatPct,
          all_prices: allPrices,
          unit_label: unitLabel || null,
          unit_price: unitPrice,
          cat_unit_rank: null,
          cat_unit_total: 0,
          unit_vs_median_pct: 0,
          hist_median: histMed,
          vs_hist_median_pct: vsHistPct,
          is_hist_low: !!(flags & 1),
          is_fake_promo: !!(flags & 2),
          max_saving: Math.round(maxSaving * 100) / 100,
          max_discount_pct: Math.round(Math.max(0, beatPct, vsHistPct, offerDiscPct) * 10) / 10,
        }});
      }}
      return out;
    }}

    const allStoreCache = {{}};
    function getItemsForTab(storeCode, tabId) {{
      if (tabId === "all") {{
        if (!allStoreCache[storeCode]) {{
          allStoreCache[storeCode] = buildAllStoreItems(storeCode);
        }}
        return allStoreCache[storeCode];
      }}
      return DATA.stores[storeCode].tabs[tabId] || [];
    }}

    function syncChipsUI() {{
      document.getElementById("chip-single").classList.toggle("on", onlySingleBuy);
      document.getElementById("chip-no-alcohol").classList.toggle("on", hideAlcohol);
      document.getElementById("chip-no-baby-pet").classList.toggle("on", hideBabyPet);
      const kwChip = document.getElementById("chip-kw-clear");
      if (activeKeyword) {{
        kwChip.style.display = "inline-block";
        kwChip.textContent = `🔥 關鍵字：${{activeKeyword.label}} ✕`;
      }} else {{
        kwChip.style.display = "none";
      }}
    }}

    function heatColor(avgDisc) {{
      if (avgDisc >= 35) return "#dc2626";
      if (avgDisc >= 28) return "#ea580c";
      if (avgDisc >= 22) return "#d97706";
      if (avgDisc >= 15) return "#0d9488";
      return "#3b82f6";
    }}

    function selectKeywordFilter(kwObj, switchToTab) {{
      if (activeKeyword && activeKeyword.id === kwObj.id && !switchToTab) {{
        activeKeyword = null;
      }} else {{
        activeKeyword = kwObj;
        if (switchToTab) {{
          currentTab = switchToTab;
        }} else if (currentTab === "overall") {{
          currentTab = "all";
        }}
      }}
      selectedCat = "";
      renderAll();
    }}

    function renderHeatPanel(st) {{
      const panel = document.getElementById("heat-panel");
      const body = document.getElementById("heat-body");
      const toggleBtn = document.getElementById("btn-toggle-heat");
      const heat = st.heat;

      if (!heat || !heat.hot_total || !heat.tags.length || !heat.keywords.length) {{
        panel.style.display = "none";
        return;
      }}
      panel.style.display = "block";
      document.getElementById("heat-sub").textContent = `（共 ${{heat.hot_total}} 件熱門優惠）`;
      body.classList.toggle("collapsed", heatCollapsed);
      toggleBtn.textContent = heatCollapsed ? "展開熱度圖" : "收合熱度圖";

      if (heatCollapsed) return;

      // 1) Render Interactive SVG Sankey Flow (Left Tags -> Right Keywords)
      const W = 540;
      const H = 264;
      const padY = 10;
      const nodeGap = 7;
      const leftX = 4;
      const nodeW = 128;
      const rightX = W - nodeW - 4;
      const x1 = leftX + nodeW;
      const x2 = rightX;
      const cx1 = x1 + (x2 - x1) * 0.42;
      const cx2 = x2 - (x2 - x1) * 0.42;

      const tags = heat.tags;
      const kws = heat.keywords;
      const flows = heat.flows;

      const leftTotal = tags.reduce((s, t) => s + t.count, 0) || 1;
      const rightFlowTotals = {{}};
      for (const [, kid, cnt] of flows) {{
        rightFlowTotals[kid] = (rightFlowTotals[kid] || 0) + cnt;
      }}
      const rightTotal = kws.reduce((s, k) => s + (rightFlowTotals[k.id] || k.count), 0) || 1;

      const availL = H - padY * 2 - nodeGap * Math.max(0, tags.length - 1);
      const availR = H - padY * 2 - nodeGap * Math.max(0, kws.length - 1);

      const leftPos = {{}};
      let cy = padY;
      for (const t of tags) {{
        const h = Math.max(22, (t.count / leftTotal) * availL);
        leftPos[t.id] = {{ y: cy, h, outY: cy, item: t }};
        cy += h + nodeGap;
      }}
      // Normalize if min-height pushed total beyond H
      const maxL = cy - nodeGap + padY;

      const rightPos = {{}};
      cy = padY;
      for (const k of kws) {{
        const wVal = rightFlowTotals[k.id] || k.count;
        const h = Math.max(20, (wVal / rightTotal) * availR);
        rightPos[k.id] = {{ y: cy, h, inY: cy, flowSum: wVal, item: k }};
        cy += h + nodeGap;
      }}
      const maxR = cy - nodeGap + padY;
      const svgH = Math.max(H, Math.ceil(Math.max(maxL, maxR)));

      const ribbonEls = [];
      for (let i = 0; i < flows.length; i++) {{
        const [tid, kid, cnt, avgD] = flows[i];
        const lp = leftPos[tid];
        const rp = rightPos[kid];
        if (!lp || !rp) continue;
        const lh = Math.max(2, (cnt / lp.item.count) * lp.h);
        const rh = Math.max(2, (cnt / Math.max(1, rp.flowSum)) * rp.h);
        const ly0 = lp.outY;
        const ly1 = Math.min(lp.y + lp.h, ly0 + lh);
        lp.outY = ly1;
        const ry0 = rp.inY;
        const ry1 = Math.min(rp.y + rp.h, ry0 + rh);
        rp.inY = ry1;

        const d = `M ${{x1}} ${{ly0.toFixed(1)}} C ${{cx1.toFixed(1)}} ${{ly0.toFixed(1)}}, ${{cx2.toFixed(1)}} ${{ry0.toFixed(1)}}, ${{x2}} ${{ry0.toFixed(1)}} L ${{x2}} ${{ry1.toFixed(1)}} C ${{cx2.toFixed(1)}} ${{ry1.toFixed(1)}}, ${{cx1.toFixed(1)}} ${{ly1.toFixed(1)}}, ${{x1}} ${{ly1.toFixed(1)}} Z`;
        ribbonEls.push(
          `<path class="flow-ribbon" data-tid="${{tid}}" data-kid="${{kid}}" data-cnt="${{cnt}}" data-disc="${{avgD}}" d="${{d}}" fill="${{lp.item.color}}" opacity="0.34" />`
        );
      }}

      const leftNodeEls = tags.map(t => {{
        const p = leftPos[t.id];
        const midY = p.y + p.h / 2;
        return `
          <g class="flow-node" data-side="left" data-tid="${{t.id}}" data-tab="${{t.tab}}">
            <rect x="${{leftX}}" y="${{p.y.toFixed(1)}}" width="${{nodeW}}" height="${{p.h.toFixed(1)}}" rx="6" fill="${{t.color}}" opacity="0.9" />
            <text x="${{leftX + 7}}" y="${{(midY + 4).toFixed(1)}}" fill="#fff" font-size="11" font-weight="700">${{esc(t.label)}}</text>
            <text x="${{leftX + nodeW - 6}}" y="${{(midY + 4).toFixed(1)}}" fill="#fff" font-size="10.5" font-weight="700" text-anchor="end">${{t.share}}%</text>
          </g>
        `;
      }}).join("");

      const rightNodeEls = kws.map(k => {{
        const p = rightPos[k.id];
        const midY = p.y + p.h / 2;
        const col = heatColor(k.avg_disc);
        const isAct = activeKeyword && activeKeyword.id === k.id;
        return `
          <g class="flow-node" data-side="right" data-kid="${{k.id}}">
            <rect x="${{rightX}}" y="${{p.y.toFixed(1)}}" width="${{nodeW}}" height="${{p.h.toFixed(1)}}" rx="6" fill="${{col}}" opacity="${{isAct ? "1" : "0.86"}}" stroke="${{isAct ? "#fff" : "none"}}" stroke-width="${{isAct ? "2" : "0"}}" />
            <text x="${{rightX + 7}}" y="${{(midY + 4).toFixed(1)}}" fill="#fff" font-size="11" font-weight="700">${{esc(k.label)}}</text>
            <text x="${{rightX + nodeW - 6}}" y="${{(midY + 4).toFixed(1)}}" fill="#fff" font-size="10.5" font-weight="700" text-anchor="end">${{k.share}}%</text>
          </g>
        `;
      }}).join("");

      const svgWrap = document.getElementById("flow-svg-wrap");
      svgWrap.innerHTML = `<svg class="flow-svg" viewBox="0 0 ${{W}} ${{svgH}}" role="img" aria-label="優惠熱度流向圖">${{ribbonEls.join("")}}${{leftNodeEls}}${{rightNodeEls}}</svg>`;

      const infoEl = document.getElementById("flow-info");
      const defaultInfo = "💡 滑鼠移到或點擊任何 Tag／流向／關鍵字，即可查看詳細佔比並即時篩選下方貨品。";
      const tagMap = Object.fromEntries(tags.map(t => [t.id, t]));
      const kwMap = Object.fromEntries(kws.map(k => [k.id, k]));

      const allRibbons = svgWrap.querySelectorAll(".flow-ribbon");
      function resetFlowHighlight() {{
        allRibbons.forEach(r => r.setAttribute("opacity", "0.34"));
        infoEl.textContent = defaultInfo;
      }}

      allRibbons.forEach(r => {{
        r.addEventListener("mouseenter", () => {{
          const tid = r.dataset.tid;
          const kid = r.dataset.kid;
          allRibbons.forEach(x => x.setAttribute("opacity", x === r ? "0.88" : "0.1"));
          const t = tagMap[tid];
          const k = kwMap[kid];
          const pctOfTag = Math.round((Number(r.dataset.cnt) / Math.max(1, t.count)) * 100);
          infoEl.innerHTML = `<strong>${{esc(t.label)}}</strong> → <strong>${{esc(k.label)}}</strong>：<b>${{r.dataset.cnt}} 件</b>（佔該標籤 ${{pctOfTag}}%，平均跌幅 -${{r.dataset.disc}}%）`;
        }});
        r.addEventListener("mouseleave", resetFlowHighlight);
        r.addEventListener("click", () => {{
          const t = tagMap[r.dataset.tid];
          const k = kwMap[r.dataset.kid];
          if (k) selectKeywordFilter(k, t ? t.tab : "all");
        }});
      }});

      svgWrap.querySelectorAll(".flow-node").forEach(n => {{
        n.addEventListener("mouseenter", () => {{
          if (n.dataset.side === "left") {{
            const tid = n.dataset.tid;
            const t = tagMap[tid];
            allRibbons.forEach(r => r.setAttribute("opacity", r.dataset.tid === tid ? "0.78" : "0.1"));
            infoEl.innerHTML = `<strong>${{esc(t.label)}}</strong>：共 <b>${{t.count}} 件</b>（熱度佔比 ${{t.share}}%，平均跌幅 -${{t.avg_disc}}%）— 點擊切換分頁`;
          }} else {{
            const kid = n.dataset.kid;
            const k = kwMap[kid];
            allRibbons.forEach(r => r.setAttribute("opacity", r.dataset.kid === kid ? "0.78" : "0.1"));
            infoEl.innerHTML = `<strong>${{esc(k.label)}}</strong>：共 <b>${{k.count}} 件</b>（佔今日優惠 ${{k.share}}%，平均跌幅 -${{k.avg_disc}}%）— 點擊篩選貨品`;
          }}
        }});
        n.addEventListener("mouseleave", resetFlowHighlight);
        n.addEventListener("click", () => {{
          if (n.dataset.side === "left") {{
            currentTab = n.dataset.tab || "overall";
            activeKeyword = null;
            selectedCat = "";
            renderAll();
          }} else {{
            const k = kwMap[n.dataset.kid];
            if (k) selectKeywordFilter(k, null);
          }}
        }});
      }});

      // 2) Render Heat Share Keyword Grid
      const maxShare = Math.max(...kws.map(k => k.share), 1);
      const kwGrid = document.getElementById("kw-grid");
      kwGrid.innerHTML = kws.map(k => {{
        const col = heatColor(k.avg_disc);
        const barW = Math.max(10, Math.round((k.share / maxShare) * 100));
        const isAct = activeKeyword && activeKeyword.id === k.id;
        return `
          <button class="kw-tile ${{isAct ? "active" : ""}}" data-kid="${{k.id}}" type="button" style="border-left:4px solid ${{col}};">
            <div class="kw-top">
              <span>${{esc(k.label)}}</span>
              <span class="kw-share" style="color:${{col}};">${{k.share}}%</span>
            </div>
            <div class="kw-bar-bg">
              <div class="kw-bar-fill" style="width:${{barW}}%;background:${{col}};"></div>
            </div>
            <div class="kw-meta">
              <span>${{k.count}} 件</span>
              <span>均跌 -${{Math.round(k.avg_disc)}}%</span>
            </div>
          </button>
        `;
      }}).join("");

      kwGrid.querySelectorAll(".kw-tile").forEach(btn => {{
        btn.addEventListener("click", () => {{
          const k = kwMap[btn.dataset.kid];
          if (k) selectKeywordFilter(k, null);
        }});
      }});
    }}

    function renderStores() {{
      const bar = document.getElementById("store-bar");
      bar.innerHTML = DATA.store_order.map(code => {{
        const st = DATA.stores[code];
        const active = code === currentStore ? "active" : "";
        return `<button class="store-btn ${{active}}" data-store="${{code}}">${{esc(st.label)}}</button>`;
      }}).join("");

      bar.querySelectorAll(".store-btn").forEach(btn => {{
        btn.addEventListener("click", () => {{
          currentStore = btn.dataset.store;
          localStorage.setItem("hk_pw_store", currentStore);
          selectedCat = "";
          activeKeyword = null;
          renderAll();
        }});
      }});
    }}

    function renderPromoBanner(st) {{
      const banner = document.getElementById("promo-banner");
      const pr = st.promos;
      if (!pr) {{
        banner.style.display = "none";
        return;
      }}
      banner.style.display = "flex";
      const statTxt = pr.offer_total > 0
        ? `共 ${{pr.offer_total}} 款優惠中` + (pr.max_disc_pct >= 15 ? ` · 最高減 ${{pr.max_disc_pct}}%` : "")
        : "暫未見多買推廣，可睇下方單件低價";
      const offLink = pr.official_url
        ? `<a class="promo-official" href="${{pr.official_url}}" target="_blank" rel="noopener noreferrer">官網今期推廣／銀行優惠 ↗</a>`
        : "";
      const pillsHtml = (pr.campaigns && pr.campaigns.length)
        ? `<div class="promo-pills">${{pr.campaigns.map(c => {{
            const isAct = searchQuery && searchQuery.toLowerCase() === c.query.toLowerCase();
            return `<button class="promo-pill ${{isAct ? "active" : ""}}" data-promo-q="${{esc(c.query)}}" type="button">${{c.icon}} ${{esc(c.label)}}<span class="pcnt">(${{c.count}})</span></button>`;
          }}).join("")}}</div>`
        : "";

      banner.innerHTML = `
        <div class="promo-top">
          <div class="promo-heading">
            <span>📣【${{esc(st.label)}}】即時最新推廣優惠</span>
            <span class="promo-stat">${{statTxt}}</span>
          </div>
          ${{offLink}}
        </div>
        ${{pillsHtml}}
      `;

      banner.querySelectorAll("[data-promo-q]").forEach(btn => {{
        btn.onclick = () => {{
          const q = btn.dataset.promoQ;
          const sInput = document.getElementById("search-input");
          if (searchQuery && searchQuery.toLowerCase() === q.toLowerCase()) {{
            searchQuery = "";
            sInput.value = "";
          }} else {{
            searchQuery = q;
            sInput.value = q;
            currentTab = "all";
            selectedCat = "";
            activeKeyword = null;
          }}
          searchCatOnly = false;
          renderAll();
          const cardsEl = document.getElementById("cards-container");
          if (searchQuery && cardsEl) {{
            cardsEl.scrollIntoView({{ behavior: "smooth", block: "start" }});
          }}
        }};
      }});
    }}

    function renderHeader(st) {{
      document.documentElement.style.setProperty("--accent", st.accent);
      renderPromoBanner(st);
      document.getElementById("page-title").textContent = `🛒【${{st.label}}】每日樓下超市必買精選`;
      document.getElementById("page-meta").textContent =
        `更新時間：${{DATA.generated_at}} ｜ 掃描 ${{st.total}} 件貨品`;
      document.getElementById("hist-badge").textContent =
        DATA.history_snapshot_count > 0
          ? `🕰️ 已對比過去 ${{DATA.history_days}} 日（${{DATA.history_snapshot_count}} 個官方歷史快照）`
          : `⚡ 即時格價模式（未載入歷史快照）`;
    }}

    function renderTabs(st) {{
      const bar = document.getElementById("tab-bar");
      bar.innerHTML = TAB_META.map(t => {{
        const countHtml = t.id === "compare"
          ? ""
          : `<span class="cnt">(${{t.id === "all" ? st.total : (st.tabs[t.id] || []).length}})</span>`;
        const active = t.id === currentTab ? "active" : "";
        return `<button class="tab-btn ${{active}}" data-tab="${{t.id}}">${{t.label}}${{countHtml}}</button>`;
      }}).join("");

      bar.querySelectorAll(".tab-btn").forEach(btn => {{
        btn.addEventListener("click", () => {{
          currentTab = btn.dataset.tab;
          selectedCat = "";
          renderTabs(st);
          renderCategorySelect(st);
          renderCards(st);
        }});
      }});

      const meta = TAB_META.find(t => t.id === currentTab);
      document.getElementById("tab-desc").textContent = meta ? meta.desc : "";
    }}

    function renderCategorySelect(st) {{
      const items = getItemsForTab(currentStore, currentTab);
      const cats = [...new Set(items.map(i => i.cat1).filter(Boolean))].sort();
      const sel = document.getElementById("cat-select");
      sel.innerHTML = `<option value="">全部分類（${{items.length}} 件）</option>` +
        cats.map(c => `<option value="${{esc(c)}}" ${{c === selectedCat ? "selected" : ""}}>${{esc(c)}}</option>`).join("");
    }}

    // 香港日常關鍵字 → 消委會官方分類別名（實現分類先行精準搜尋）
    const SEARCH_CAT_ALIASES = [
      ["廁紙", ["紙品", "衛生紙"]],
      ["紙巾", ["紙品", "衛生紙", "面紙", "濕巾"]],
      ["洗頭水", ["頭髮護理", "洗髮"]],
      ["洗髮", ["頭髮護理", "洗髮"]],
      ["沖涼", ["沐浴露", "皂液"]],
      ["沐浴", ["沐浴露", "皂液"]],
      ["牙膏", ["口腔護理", "牙膏"]],
      ["衛生巾", ["女士衛生用品"]],
      ["m巾", ["女士衛生用品"]],
      ["食油", ["食用油", "煮食油"]],
      ["橄欖油", ["食用油", "煮食油"]],
      ["花生油", ["食用油", "煮食油"]],
      ["零食", ["小食", "糖果"]],
      ["薯片", ["小食"]],
      ["曲奇", ["餅乾"]],
      ["公仔麵", ["即食麵", "快熟粉"]],
      ["意粉", ["非即食意式粉麵", "意粉"]],
      ["鮮奶", ["牛奶"]],
      ["豆奶", ["豆漿", "豆奶"]],
      ["茶", ["咖啡 / 茶包", "茶"]],
      ["咖啡", ["咖啡 / 茶包", "咖啡"]],
      ["洗衣", ["洗衣用品"]],
      ["洗潔精", ["清潔用品"]],
      ["尿片", ["嬰兒用品", "紙尿片"]],
      ["紅酒", ["酒類", "葡萄酒"]],
      ["白酒", ["酒類", "葡萄酒"]],
      ["啤酒", ["啤酒", "酒類"]],
    ];

    function getCategorySearchTier(item, q) {{
      const c1 = (item.cat1 || "").toLowerCase();
      const c2 = (item.cat2 || "").toLowerCase();
      const c3 = (item.cat3 || "").toLowerCase();
      const terms = [q];
      for (const [alias, targets] of SEARCH_CAT_ALIASES) {{
        if (q.includes(alias)) {{
          for (const t of targets) terms.push(t.toLowerCase());
        }}
      }}
      for (const t of terms) {{
        if (c3.includes(t)) return 3;
      }}
      for (const t of terms) {{
        if (c2.includes(t)) return 2;
      }}
      for (const t of terms) {{
        if (c1.includes(t)) return 1;
      }}
      return 0;
    }}

    function applyFiltersAndSort(rawItems) {{
      let items = rawItems.slice();

      if (selectedCat) {{
        items = items.filter(i => i.cat1 === selectedCat);
      }}
      if (activeKeyword && activeKeyword.id) {{
        items = items.filter(i => i.topic === activeKeyword.id);
      }}
      if (onlySingleBuy) {{
        items = items.filter(i => (i.min_qty || 1) === 1);
      }}
      if (hideAlcohol) {{
        items = items.filter(i => !(i.cat1 || "").includes("酒"));
      }}
      if (hideBabyPet) {{
        items = items.filter(i => {{
          const txt = `${{i.cat1 || ""}} ${{i.cat2 || ""}} ${{i.cat3 || ""}} ${{i.name || ""}}`;
          return !/嬰兒|奶粉|尿片|寵物|貓糧|狗糧/.test(txt);
        }});
      }}

      let catHitCount = 0;
      let nameOnlyCount = 0;
      if (searchQuery) {{
        const q = searchQuery.toLowerCase();
        const catHits = [];
        const nameHits = [];
        for (const it of items) {{
          const tier = getCategorySearchTier(it, q);
          const nameHit = (it.name || "").toLowerCase().includes(q) || (it.offer_text || "").toLowerCase().includes(q);
          if (tier > 0) {{
            catHits.push({{ it, tier }});
          }} else if (nameHit) {{
            nameHits.push(it);
          }}
        }}
        catHitCount = catHits.length;
        nameOnlyCount = nameHits.length;

        const sortBucket = arr => {{
          if (sortMode === "saving") arr.sort((a, b) => (b.max_saving || 0) - (a.max_saving || 0));
          else if (sortMode === "discount") arr.sort((a, b) => (b.max_discount_pct || 0) - (a.max_discount_pct || 0));
          else if (sortMode === "price_asc") arr.sort((a, b) => a.effective_price - b.effective_price);
          else if (sortMode === "unit_asc") arr.sort((a, b) => (a.unit_price ?? 999999) - (b.unit_price ?? 999999));
        }};

        if (sortMode === "default") {{
          catHits.sort((a, b) => b.tier - a.tier || (b.it.score || 0) - (a.it.score || 0));
        }} else {{
          const onlyIts = catHits.map(x => x.it);
          sortBucket(onlyIts);
          catHits.length = 0;
          onlyIts.forEach(it => catHits.push({{ it, tier: 1 }}));
        }}
        sortBucket(nameHits);

        const orderedCat = catHits.map(x => x.it);
        items = (searchCatOnly && catHitCount > 0) ? orderedCat : orderedCat.concat(nameHits);
        return {{ items, catHitCount, nameOnlyCount }};
      }}

      if (sortMode === "saving") {{
        items.sort((a, b) => (b.max_saving || 0) - (a.max_saving || 0));
      }} else if (sortMode === "discount") {{
        items.sort((a, b) => (b.max_discount_pct || 0) - (a.max_discount_pct || 0));
      }} else if (sortMode === "price_asc") {{
        items.sort((a, b) => a.effective_price - b.effective_price);
      }} else if (sortMode === "unit_asc") {{
        items.sort((a, b) => (a.unit_price ?? 999999) - (b.unit_price ?? 999999));
      }}

      return {{ items, catHitCount, nameOnlyCount }};
    }}

    function toggleCartItem(item) {{
      const key = `${{currentStore}}::${{item.code}}`;
      if (cart[key]) {{
        delete cart[key];
      }} else {{
        cart[key] = {{
          key,
          store: currentStore,
          store_label: DATA.stores[currentStore].label,
          code: item.code,
          name: item.name,
          effective_price: item.effective_price,
          shelf_price: item.shelf_price,
          min_qty: item.min_qty || 1,
          bundle_total: item.bundle_total || item.effective_price,
          offer_text: item.offer_text || "",
          max_saving_total: Math.round((item.max_saving || 0) * (item.min_qty || 1) * 100) / 100,
        }};
      }}
      saveCart();
      renderCards(DATA.stores[currentStore]);
    }}

    function renderCompareBoard(st) {{
      const container = document.getElementById("cards-container");
      const hintEl = document.getElementById("search-hint");
      hintEl.style.display = "none";

      // 收集全庫所有有單位價嘅 cat2||cat3 供自由下拉選擇（避免「包裝」「罐裝」跨類撞名）
      const allPairCounts = {{}};
      for (const row of DATA.catalog) {{
        const c2 = row[4];
        const c3 = row[5];
        const ul = row[7];
        if (c3 && ul) {{
          const pk = `${{c2}}||${{c3}}`;
          allPairCounts[pk] = (allPairCounts[pk] || 0) + 1;
        }}
      }}
      const allPairList = Object.entries(allPairCounts)
        .filter(([, cnt]) => cnt >= 3)
        .sort((a, b) => b[1] - a[1]);

      const activePreset = COMPARE_PRESETS.find(p => p.id === cmpPresetId) || COMPARE_PRESETS[0];

      // 從全庫篩出目標品類所有具單位價嘅貨品
      const rawMatched = [];
      for (const row of DATA.catalog) {{
        const [code, brand, name, cat1, cat2, cat3, topic, unitLabel, storeMap] = row;
        if (!unitLabel) continue;
        if (cmpCustomPair) {{
          if (`${{cat2}}||${{cat3}}` !== cmpCustomPair) continue;
        }} else {{
          if (activePreset.matchField === "pair") {{
            if (`${{cat2}}||${{cat3}}` !== activePreset.matchVal) continue;
          }} else if (activePreset.matchField === "cat2") {{
            if (cat2 !== activePreset.matchVal) continue;
          }} else {{
            if (cat3 !== activePreset.matchVal) continue;
          }}
          if (activePreset.includeRe && !new RegExp(activePreset.includeRe).test(`${{name}} ${{cat3}}`)) continue;
          if (activePreset.excludeRe && new RegExp(activePreset.excludeRe).test(`${{name}} ${{cat3}}`)) continue;
        }}

        let chosenStore = null;
        let chosenArr = null;
        if (cmpScope === "current_store") {{
          if (!storeMap[currentStore]) continue;
          chosenStore = currentStore;
          chosenArr = storeMap[currentStore];
        }} else {{
          for (const [sc, arr] of Object.entries(storeMap)) {{
            if (arr[4] === null || arr[4] === undefined) continue;
            if (!chosenArr || arr[0] < chosenArr[0]) {{
              chosenStore = sc;
              chosenArr = arr;
            }}
          }}
        }}
        if (!chosenArr || chosenArr[4] === null || chosenArr[4] === undefined) continue;
        const [eff, shelf, minQty, offerText, unitPrice, histMed] = chosenArr;
        if (onlySingleBuy && minQty > 1) continue;
        if (searchQuery) {{
          const q = searchQuery.toLowerCase();
          if (!name.toLowerCase().includes(q) && !(brand || "").toLowerCase().includes(q)) continue;
        }}

        rawMatched.push({{
          code,
          brand: brand || name.split(" ")[0],
          name,
          cat3,
          unitLabel,
          unitPrice,
          storeCode: chosenStore,
          storeLabel: DATA.store_labels[chosenStore] || chosenStore,
          effective_price: eff,
          shelf_price: shelf,
          min_qty: minQty,
          bundle_total: Math.round(eff * minQty * 100) / 100,
          offer_text: offerText,
          max_saving: Math.round(Math.max(0, shelf - eff, histMed ? (histMed - eff) : 0) * 100) / 100,
        }});
      }}

      // 按單位分類，防止混雜比較（例：盒裝面紙有 100抽 vs 盒；廚房紙有 卷 vs 100張）
      const unitCounts = {{}};
      for (const r of rawMatched) {{
        unitCounts[r.unitLabel] = (unitCounts[r.unitLabel] || 0) + 1;
      }}
      const unitKeys = Object.entries(unitCounts).sort((a, b) => b[1] - a[1]).map(x => x[0]);
      if (!cmpUnitFilter || !unitCounts[cmpUnitFilter]) {{
        if (!cmpCustomPair && activePreset.defaultUnit && unitCounts[activePreset.defaultUnit]) {{
          cmpUnitFilter = activePreset.defaultUnit;
        }} else {{
          cmpUnitFilter = unitKeys[0] || "";
        }}
      }}

      const boardKey = cmpCustomPair || activePreset.id;
      const boardSearchLabel = cmpCustomPair
        ? cmpCustomPair.split("||")[1]
        : activePreset.label.replace(/^[^\\s]+\\s*/, "").replace(/\\s*\\([^)]*\\)/, "");
      const activeHktvRows = hktvEntries
        .filter(e => e.boardKey === boardKey && (!cmpUnitFilter || e.unitLabel === cmpUnitFilter))
        .map(e => ({{
          code: e.id,
          brand: "📦 HKTVmall 原箱",
          name: e.name,
          cat3: boardSearchLabel,
          unitLabel: e.unitLabel,
          unitPrice: e.unitPrice,
          storeCode: "HKTVMALL",
          storeLabel: "HKTVmall",
          effective_price: e.price,
          shelf_price: e.price,
          min_qty: 1,
          bundle_total: e.price,
          offer_text: `原箱 ${{e.qtyDesc}}`,
          max_saving: 0,
          isHktvCustom: true,
        }}));

      let list = rawMatched
        .filter(r => !cmpUnitFilter || r.unitLabel === cmpUnitFilter)
        .concat(activeHktvRows)
        .sort((a, b) => a.unitPrice - b.unitPrice || a.effective_price - b.effective_price);

      if (cmpBestPerBrand) {{
        const seenB = new Set();
        list = list.filter(r => {{
          if (r.isHktvCustom) return true;
          const bk = (r.brand || "").toLowerCase();
          if (seenB.has(bk)) return false;
          seenB.add(bk);
          return true;
        }});
      }}

      const marketPrices = list.filter(x => !x.isHktvCustom).map(x => x.unitPrice);
      const sortedPrices = marketPrices.length ? marketPrices : list.map(x => x.unitPrice);
      const medianP = sortedPrices.length ? sortedPrices[Math.floor(sortedPrices.length / 2)] : 0;
      const allPrices = list.map(x => x.unitPrice);
      const maxP = allPrices.length ? Math.max(...allPrices) : 1;

      const groupsHtml = COMPARE_GROUPS.map(g => `
        <button class="cmp-grp-btn ${{!cmpCustomPair && g.id === cmpGroupId ? "active" : ""}}" data-grp="${{g.id}}" type="button">${{g.label}}</button>
      `).join("");

      const groupPresets = COMPARE_PRESETS.filter(p => p.grp === cmpGroupId);
      const presetsHtml = groupPresets.map(p => `
        <button class="cmp-preset-btn ${{!cmpCustomPair && p.id === cmpPresetId ? "active" : ""}}" data-preset="${{p.id}}" type="button">${{p.label}}</button>
      `).join("");

      const customOpts = `<option value="">＋ 更多細分類（全庫 ${{allPairList.length}} 類）</option>` +
        allPairList.map(([pk, cnt]) => {{
          const [c2, c3] = pk.split("||");
          const lbl = c2 === c3 ? c3 : `${{c2}} › ${{c3}}`;
          return `<option value="${{esc(pk)}}" ${{pk === cmpCustomPair ? "selected" : ""}}>${{esc(lbl)}} (${{cnt}})</option>`;
        }}).join("");

      const unitPillsHtml = unitKeys.length > 1
        ? unitKeys.map(u => `<button class="chip ${{u === cmpUnitFilter ? "on" : ""}}" data-u="${{esc(u)}}" type="button">按每${{esc(u)}} (${{unitCounts[u]}})</button>`).join("")
        : (cmpUnitFilter ? `<span style="font-size:0.8rem;color:var(--muted);font-weight:700;">比較標準：每${{esc(cmpUnitFilter)}}（共 ${{list.length}} 款）</span>` : "");

      const coreCatTerm = shortCategoryTerm(boardSearchLabel);
      const bestMarketPrice = marketPrices.length ? Math.min(...marketPrices) : 0;
      const ceilingHtml = buildCartonCeilingHint(bestMarketPrice, cmpUnitFilter, boardSearchLabel);

      // 整理每個牌子嘅最高排名，建立「⚡ 心水牌子快閃跳轉」列
      const brandRanks = [];
      const seenJumpBrand = new Set();
      for (let i = 0; i < list.length; i++) {{
        const it = list[i];
        if (it.isHktvCustom) continue;
        const bk = (it.brand || "").trim();
        if (!bk || seenJumpBrand.has(bk.toLowerCase())) continue;
        seenJumpBrand.add(bk.toLowerCase());
        brandRanks.push({{
          brand: bk,
          brandKey: bk.toLowerCase(),
          rank: i + 1,
          unitPrice: it.unitPrice,
          storeLabel: it.storeLabel,
          firstIdx: i,
        }});
      }}
      const brandJumpHtml = brandRanks.length >= 2 ? `
        <div class="brand-jump-box">
          <div class="brand-jump-head">
            <span><strong>⚡ 牌子快閃定位</strong>（共 ${{brandRanks.length}} 個牌子，點擊即跳去現時排名）</span>
            <span id="brand-jump-status"></span>
          </div>
          <div class="brand-jump-pills">
            ${{brandRanks.map(b => `<button class="brand-jump-btn" data-jump-brand="${{esc(b.brandKey)}}" type="button">${{esc(b.brand)}}<span class="rk">#${{b.rank}}</span></button>`).join("")}}
          </div>
        </div>
      ` : "";

      const rowsHtml = list.length ? list.map((it, idx) => {{
        const barW = Math.max(8, Math.round((it.unitPrice / Math.max(0.01, maxP)) * 100));
        const vsMed = medianP > 0 ? Math.round(((medianP - it.unitPrice) / medianP) * 100) : 0;
        const barCol = it.isHktvCustom ? "#65a30d" : (idx === 0 ? "#059669" : (vsMed >= 10 ? "#0d9488" : (vsMed >= -10 ? "#d97706" : "#dc2626")));
        const diffTxt = vsMed > 0 ? `平超市中位 ${{vsMed}}%` : (vsMed < 0 ? `貴超市中位 ${{Math.abs(vsMed)}}%` : "貼近中位");
        const cartKey = `${{it.storeCode}}::${{it.code}}`;
        const inCart = !!cart[cartKey];
        const rowCls = it.isHktvCustom ? "hktv-custom" : (idx === 0 ? "best" : "");
        const bKeyAttr = (it.brand || "").trim().toLowerCase();
        // 精準短詞：品牌 + 核心品類 + 原箱（比用消委會長貨名命中率高得多）
        const hktvUrl = buildHktvSearchUrl(`${{it.brand}} ${{coreCatTerm}}`, true);
        const rightAction = it.isHktvCustom
          ? `<button class="cmp-add-btn" data-hktv-rm="${{esc(it.code)}}" type="button">✕ 移除</button>`
          : `<a class="hktv-link" href="${{hktvUrl}}" target="_blank" rel="noopener noreferrer" data-hktv-pick="${{esc(it.brand + " " + coreCatTerm)}}">查原箱 ↗</a>`;
        return `
          <div class="cmp-row ${{rowCls}}" data-row-brand="${{esc(bKeyAttr)}}" id="cmp-row-${{idx}}">
            <div class="cmp-rank">${{idx === 0 ? "🥇" : "#" + (idx + 1)}}</div>
            <div class="cmp-main">
              <div class="cmp-name-line">
                <span class="cmp-brand-badge">${{esc(it.brand)}}</span>
                <span>${{esc(it.name)}}</span>
              </div>
              <div class="cmp-bar-wrap">
                <div class="cmp-bar-track"><div class="cmp-bar-fill" style="width:${{barW}}%;background:${{barCol}};"></div></div>
                <span class="cmp-diff" style="color:${{barCol}};">${{diffTxt}}</span>
              </div>
              <div class="cmp-meta">${{esc(fmtCartLinePrice(it))}}</div>
            </div>
            <div class="cmp-right">
              <div class="cmp-unit-price">$${{it.unitPrice.toFixed(2)}}/${{esc(it.unitLabel)}}</div>
              <div style="display:flex;gap:5px;align-items:center;flex-wrap:wrap;justify-content:flex-end;">
                <span class="cmp-store-pill">${{esc(it.storeLabel)}}</span>
                ${{rightAction}}
                <button class="cmp-add-btn ${{inCart ? "added" : ""}}" data-cidx="${{idx}}" type="button">${{inCart ? "✓ 已加" : "+ 清單"}}</button>
              </div>
            </div>
          </div>
        `;
      }}).join("") : `<div class="empty">目前篩選條件下未有同單位可比貨品，試下切換「全港9店比拼」或清除搜尋。</div>`;

      const uMeta = getUnitInputMeta(cmpUnitFilter);
      const catHktvUrl = buildHktvSearchUrl(coreCatTerm, true);

      container.innerHTML = `
        <div class="cmp-board">
          <div class="cmp-groups">${{groupsHtml}}</div>
          <div class="cmp-presets">${{presetsHtml}}</div>
          <div class="cmp-toolbar">
            <div class="cmp-scope-group">
              <button class="chip ${{cmpScope === "all_stores" ? "on" : ""}}" id="cmp-scope-all" type="button">🌐 全港9店跨店比拼</button>
              <button class="chip ${{cmpScope === "current_store" ? "on" : ""}}" id="cmp-scope-cur" type="button">🏪 只睇${{esc(st.label)}}</button>
              <button class="chip ${{cmpBestPerBrand ? "on" : ""}}" id="cmp-per-brand" type="button">每牌子只睇最平1款</button>
              <select class="cmp-sub-select" id="cmp-custom-select">${{customOpts}}</select>
            </div>
            <div class="cmp-unit-group">${{unitPillsHtml}}</div>
          </div>
          <div class="hktv-box">
            <div class="hktv-step-row">
              <span><strong>📦 HKTVmall 原箱格價：</strong>① 查原箱價（亦可點下方牌子「查原箱 ↗」）→ ② 填價錢數量即場插隊！</span>
              <a class="hktv-link" href="${{catHktvUrl}}" target="_blank" rel="noopener noreferrer">① 搜「${{esc(coreCatTerm)}} 原箱」↗</a>
            </div>
            ${{ceilingHtml ? `<div class="hktv-ceiling"><span>${{ceilingHtml}}</span><span class="hktv-tip">💡 開頁後勾「HKTVmall 派送」＋排「銷量最高」最準</span></div>` : ""}}
            <div class="hktv-form">
              <input id="hktv-name" type="text" value="${{esc(hktvDraftName)}}" placeholder="備註名（例：維達原箱）" style="width:155px;" />
              <input id="hktv-price" type="number" step="0.1" min="0" placeholder="原箱價 $" style="width:95px;" />
              <input id="hktv-single" type="number" step="any" min="0" placeholder="${{esc(uMeta.singlePh)}}" style="width:148px;" />
              <span style="color:var(--muted);font-weight:700;">×</span>
              <input id="hktv-mult" type="number" step="any" min="1" value="1" placeholder="${{esc(uMeta.multPh)}}" style="width:118px;" />
              <span class="hktv-preview" id="hktv-preview"></span>
              <button class="btn-primary" id="btn-hktv-add" type="button" style="padding:6px 12px;font-size:0.82rem;background:#65a30d;">② 加入比價</button>
            </div>
          </div>
          ${{brandJumpHtml}}
          <div class="cmp-list">${{rowsHtml}}</div>
        </div>
      `;

      // 牌子快閃定位事件：高亮該牌子所有行 + 平滑捲動到最佳排名 + 閃動提示
      let activeJumpBrand = "";
      const jumpStatusEl = document.getElementById("brand-jump-status");
      const brandRankMap = Object.fromEntries(brandRanks.map(b => [b.brandKey, b]));
      container.querySelectorAll("[data-jump-brand]").forEach(btn => {{
        btn.onclick = () => {{
          const bk = btn.dataset.jumpBrand;
          const same = activeJumpBrand === bk;
          activeJumpBrand = same ? "" : bk;

          container.querySelectorAll("[data-jump-brand]").forEach(b =>
            b.classList.toggle("active", b.dataset.jumpBrand === activeJumpBrand)
          );
          container.querySelectorAll(".cmp-row").forEach(r => {{
            r.classList.remove("brand-hl", "brand-flash");
          }});

          if (!activeJumpBrand) {{
            if (jumpStatusEl) jumpStatusEl.textContent = "";
            return;
          }}

          const info = brandRankMap[activeJumpBrand];
          const matchedRows = [...container.querySelectorAll(".cmp-row")].filter(
            r => r.dataset.rowBrand === activeJumpBrand
          );
          matchedRows.forEach(r => {{
            r.classList.add("brand-hl");
            void r.offsetWidth;
            r.classList.add("brand-flash");
          }});
          if (matchedRows.length) {{
            matchedRows[0].scrollIntoView({{ behavior: "smooth", block: "center" }});
          }}
          if (jumpStatusEl && info) {{
            const vsTop = bestMarketPrice > 0
              ? Math.round(((info.unitPrice - bestMarketPrice) / bestMarketPrice) * 100)
              : 0;
            const gapTxt = info.rank === 1 ? "🥇 現時全場第 1 名！" : `比第 1 名貴 ${{vsTop}}%`;
            jumpStatusEl.innerHTML = `<strong style="color:var(--accent);">${{esc(info.brand)}}</strong>：現排 <b>#${{info.rank}}</b>（$${{info.unitPrice.toFixed(2)}}/${{esc(cmpUnitFilter)}} · ${{esc(info.storeLabel)}}，${{gapTxt}}）`;
          }}
        }};
      }});

      const pIn = document.getElementById("hktv-price");
      const sIn = document.getElementById("hktv-single");
      const mIn = document.getElementById("hktv-mult");
      const nIn = document.getElementById("hktv-name");
      const prevEl = document.getElementById("hktv-preview");

      function calcHktvUnit() {{
        const p = parseFloat(pIn.value);
        const s = parseFloat(sIn.value);
        const m = parseFloat(mIn.value) || 1;
        if (!(p > 0) || !(s > 0) || !(m > 0)) return null;
        const totalRaw = s * m;
        const qtyUnits = uMeta.isPer100 ? (totalRaw / 100.0) : totalRaw;
        if (!(qtyUnits > 0)) return null;
        const up = Math.round((p / qtyUnits) * 100) / 100;
        const qtyDesc = m > 1 ? `${{s}}${{uMeta.unitWord}}×${{m}}` : `${{totalRaw}}${{uMeta.unitWord}}`;
        return {{ p, up, qtyDesc }};
      }}

      function updateHktvPreview() {{
        const r = calcHktvUnit();
        prevEl.textContent = r ? `= $${{r.up.toFixed(2)}}/${{cmpUnitFilter || uMeta.unitWord}}` : "";
      }}
      pIn.addEventListener("input", updateHktvPreview);
      sIn.addEventListener("input", updateHktvPreview);
      mIn.addEventListener("input", updateHktvPreview);

      document.getElementById("btn-hktv-add").onclick = () => {{
        const r = calcHktvUnit();
        if (!r) {{
          prevEl.textContent = "請輸入價錢同數量";
          return;
        }}
        const label = (nIn.value || "").trim() || `${{boardSearchLabel}} 原箱 (${{r.qtyDesc}})`;
        hktvEntries.push({{
          id: "hktv_" + Date.now(),
          boardKey,
          unitLabel: cmpUnitFilter || uMeta.unitWord,
          name: label,
          price: r.p,
          qtyDesc: r.qtyDesc,
          unitPrice: r.up,
        }});
        hktvDraftName = "";
        renderCompareBoard(st);
      }};

      container.querySelectorAll("[data-hktv-pick]").forEach(a => {{
        a.addEventListener("click", () => {{
          hktvDraftName = a.dataset.hktvPick + " (原箱)";
          if (nIn) nIn.value = hktvDraftName;
        }});
      }});
      container.querySelectorAll("[data-hktv-rm]").forEach(btn => {{
        btn.onclick = () => {{
          hktvEntries = hktvEntries.filter(e => e.id !== btn.dataset.hktvRm);
          renderCompareBoard(st);
        }};
      }});

      container.querySelectorAll("[data-grp]").forEach(btn => {{
        btn.onclick = () => {{
          cmpGroupId = btn.dataset.grp;
          cmpCustomPair = "";
          const firstInGrp = COMPARE_PRESETS.find(p => p.grp === cmpGroupId);
          if (firstInGrp) cmpPresetId = firstInGrp.id;
          cmpUnitFilter = "";
          renderCompareBoard(st);
        }};
      }});
      container.querySelectorAll("[data-preset]").forEach(btn => {{
        btn.onclick = () => {{
          cmpPresetId = btn.dataset.preset;
          cmpCustomPair = "";
          cmpUnitFilter = "";
          renderCompareBoard(st);
        }};
      }});
      document.getElementById("cmp-custom-select").onchange = e => {{
        cmpCustomPair = e.target.value;
        cmpUnitFilter = "";
        renderCompareBoard(st);
      }};
      document.getElementById("cmp-scope-all").onclick = () => {{
        cmpScope = "all_stores";
        renderCompareBoard(st);
      }};
      document.getElementById("cmp-scope-cur").onclick = () => {{
        cmpScope = "current_store";
        renderCompareBoard(st);
      }};
      document.getElementById("cmp-per-brand").onclick = () => {{
        cmpBestPerBrand = !cmpBestPerBrand;
        renderCompareBoard(st);
      }};
      container.querySelectorAll("[data-u]").forEach(btn => {{
        btn.onclick = () => {{
          cmpUnitFilter = btn.dataset.u;
          renderCompareBoard(st);
        }};
      }});
      container.querySelectorAll("[data-cidx]").forEach(btn => {{
        btn.onclick = () => {{
          const it = list[Number(btn.dataset.cidx)];
          if (!it) return;
          const key = `${{it.storeCode}}::${{it.code}}`;
          if (cart[key]) {{
            delete cart[key];
          }} else {{
            cart[key] = {{
              key,
              store: it.storeCode,
              store_label: it.storeLabel,
              code: it.code,
              name: it.name,
              effective_price: it.effective_price,
              shelf_price: it.shelf_price,
              min_qty: it.min_qty || 1,
              bundle_total: it.bundle_total || it.effective_price,
              offer_text: it.offer_text || "",
              max_saving_total: Math.round((it.max_saving || 0) * (it.min_qty || 1) * 100) / 100,
            }};
          }}
          saveCart();
          renderCompareBoard(st);
        }};
      }});
    }}

    function renderCards(st) {{
      if (currentTab === "compare") {{
        renderCompareBoard(st);
        return;
      }}
      const container = document.getElementById("cards-container");
      const hintEl = document.getElementById("search-hint");
      const rawItems = getItemsForTab(currentStore, currentTab);
      const {{ items: filtered, catHitCount, nameOnlyCount }} = applyFiltersAndSort(rawItems);

      // 若喺「全店查價」未輸入關鍵字，先顯示頭 60 件避免 DOM 過重
      const cap = (currentTab === "all" && !searchQuery && !selectedCat && !activeKeyword) ? 60 : 120;
      const items = filtered.slice(0, cap);

      if (searchQuery) {{
        hintEl.style.display = "flex";
        const parts = [];
        if (catHitCount > 0) {{
          parts.push(`📁 分類先行：<b>${{catHitCount}}</b> 件官方分類命中排最前` + (nameOnlyCount > 0 ? `（另 ${{nameOnlyCount}} 件品名含關鍵字）` : ""));
        }} else {{
          parts.push(`🔍 搵到 <b>${{filtered.length}}</b> 件品名符合「${{esc(searchQuery)}}」`);
        }}
        const actions = [];
        if (catHitCount > 0 && nameOnlyCount > 0) {{
          actions.push(`<button class="link-btn" id="btn-toggle-catonly" type="button">${{searchCatOnly ? "顯示全部相關結果" : "只睇分類精準結果"}}</button>`);
        }}
        if (currentTab !== "all") {{
          actions.push(`<button class="link-btn" id="btn-jump-all" type="button">改搜【${{esc(st.label)}}】全店 ${{st.total}} 件 →</button>`);
        }}
        hintEl.innerHTML = `<span>${{parts.join("")}}</span><span style="display:flex;gap:12px;">${{actions.join("")}}</span>`;
        const catBtn = document.getElementById("btn-toggle-catonly");
        if (catBtn) {{
          catBtn.onclick = () => {{
            searchCatOnly = !searchCatOnly;
            renderCards(st);
          }};
        }}
        const jumpBtn = document.getElementById("btn-jump-all");
        if (jumpBtn) {{
          jumpBtn.onclick = () => {{
            currentTab = "all";
            selectedCat = "";
            renderTabs(st);
            renderCategorySelect(st);
            renderCards(st);
          }};
        }}
      }} else if (currentTab === "all" && filtered.length > cap) {{
        hintEl.style.display = "flex";
        hintEl.innerHTML = `<span>共 ${{filtered.length}} 件貨品，現顯示首 ${{cap}} 件；輸入關鍵字或揀分類即可精準查價。</span>`;
      }} else {{
        hintEl.style.display = "none";
      }}

      if (!items.length) {{
        const jumpHtml = (searchQuery && currentTab !== "all")
          ? `<br /><button id="empty-jump-all" type="button">🔎 改去【${{esc(st.label)}}】全店搜尋「${{esc(searchQuery)}}」</button>`
          : "";
        container.innerHTML = `<div class="empty">暫時未有符合條件嘅貨品，試下調整篩選條件或搜尋其他關鍵字。${{jumpHtml}}</div>`;
        const jBtn = document.getElementById("empty-jump-all");
        if (jBtn) {{
          jBtn.onclick = () => {{
            currentTab = "all";
            selectedCat = "";
            renderTabs(st);
            renderCategorySelect(st);
            renderCards(st);
          }};
        }}
        return;
      }}

      container.innerHTML = `<div class="cards">` + items.map((item, idx) => {{
        const key = `${{currentStore}}::${{item.code}}`;
        const inCart = !!cart[key];
        const minQty = item.min_qty || 1;
        const priceMain = minQty > 1
          ? `<span class="eff-prefix">平均</span><span class="eff-price">${{fmtMoney(item.effective_price)}}</span><span class="eff-prefix">/件</span>`
          : `<span class="eff-price">${{fmtMoney(item.effective_price)}}</span>`;
        const shelfHtml = item.effective_price < item.shelf_price
          ? `<span class="shelf-price">原價 ${{fmtMoney(item.shelf_price)}}</span>`
          : "";
        const bundleReqHtml = minQty > 1
          ? `<span class="bundle-req">需買 ${{minQty}} 件，共 ${{fmtMoney(item.bundle_total)}}</span>`
          : "";
        const offerHtml = (item.offer_text && !isRedundantBundleOffer(item.offer_text, minQty))
          ? `<span class="offer-pill">${{esc(item.offer_text)}}</span>`
          : "";

        const reasons = [];
        if (item.is_fake_promo && item.hist_median !== null) {{
          reasons.push(`<div class="reason-line r-fake">⚠️ 標有優惠但折實 ${{fmtMoney(item.effective_price)}} 仍 ≥ 平時中位 ${{fmtMoney(item.hist_median)}}</div>`);
        }} else if (item.is_hist_low && item.hist_median !== null) {{
          reasons.push(`<div class="reason-line r-hist">🔥 破歷史低價（平時中位 ${{fmtMoney(item.hist_median)}}，低 ${{Math.round(item.vs_hist_median_pct)}}%）</div>`);
        }} else if (item.hist_median !== null && item.vs_hist_median_pct >= 10) {{
          reasons.push(`<div class="reason-line r-hist">📉 低過平時 ${{Math.round(item.vs_hist_median_pct)}}%（中位 ${{fmtMoney(item.hist_median)}}）</div>`);
        }}

        if (item.beat_second_amount > 0 && item.second_best_store) {{
          reasons.push(`<div class="reason-line r-comp">🏆 贏第2平 ${{esc(item.second_best_store)}}(${{fmtMoney(item.second_best_price)}}) 慳 $${{item.beat_second_amount.toFixed(1)}} (-${{Math.round(item.beat_second_pct)}}%)</div>`);
        }}

        if (item.unit_price !== null && item.unit_label) {{
          let uTxt = `⚖️ $${{item.unit_price.toFixed(2)}}/${{esc(item.unit_label)}}`;
          if (item.cat_unit_rank === 1 && item.cat_unit_total >= 4) {{
            uTxt += `（同類 #1/${{item.cat_unit_total}} 冠軍，平中位 ${{Math.round(item.unit_vs_median_pct)}}%）`;
          }} else if (item.unit_vs_median_pct >= 15 && item.cat_unit_total >= 4) {{
            uTxt += `（比同類中位平 ${{Math.round(item.unit_vs_median_pct)}}%）`;
          }}
          reasons.push(`<div class="reason-line r-unit">${{uTxt}}</div>`);
        }}

        const cmpHtml = (item.all_prices && item.all_prices.length > 1)
          ? `<div class="compare-bar">${{item.all_prices.map(([sc, lbl, pr]) =>
              `<span class="cmp-pill ${{sc === currentStore ? "self" : ""}}">${{esc(lbl)}} ${{fmtMoney(pr)}}</span>`
            ).join("")}}</div>`
          : "";

        return `
          <article class="card ${{inCart ? "in-cart" : ""}}">
            <div>
              <div class="card-top">
                <span class="cat-tag">${{esc(item.cat3 || item.cat1 || "綜合")}}</span>
                <span class="rank-num">#${{idx + 1}}</span>
              </div>
              <div class="prod-name">${{esc(item.name)}}</div>
            </div>
            <div class="price-block">
              <div class="price-row">
                ${{priceMain}}
                ${{shelfHtml}}
              </div>
              ${{(bundleReqHtml || offerHtml) ? `<div class="bundle-row">${{bundleReqHtml}}${{offerHtml}}</div>` : ""}}
            </div>
            ${{reasons.length ? `<div class="reasons">${{reasons.join("")}}</div>` : ""}}
            ${{cmpHtml}}
            <div class="card-actions">
              <button class="cart-btn ${{inCart ? "added" : ""}}" data-idx="${{idx}}" type="button">
                ${{inCart ? "✓ 已加入掃貨清單" : "+ 加入掃貨清單"}}
              </button>
            </div>
          </article>
        `;
      }}).join("") + `</div>`;

      container.querySelectorAll(".cart-btn").forEach(btn => {{
        btn.addEventListener("click", () => {{
          const item = items[Number(btn.dataset.idx)];
          if (item) toggleCartItem(item);
        }});
      }});
    }}

    function renderCartDock() {{
      const list = Object.values(cart);
      const dock = document.getElementById("cart-dock");
      if (!list.length) {{
        dock.classList.remove("show");
        return;
      }}
      dock.classList.add("show");
      const totalSpend = list.reduce((acc, it) => acc + (it.bundle_total || it.effective_price), 0);
      const totalSave = list.reduce((acc, it) => acc + (it.max_saving_total || 0), 0);
      document.getElementById("cart-summary").innerHTML =
        `🛒 已揀 ${{list.length}} 款 ｜ 預計總額 ${{fmtMoney(totalSpend)}}` +
        (totalSave > 0 ? `<span class="save-hl">（預計慳 ${{fmtMoney(totalSave)}}）</span>` : "");
    }}

    function renderCartModal() {{
      const list = Object.values(cart);
      const body = document.getElementById("modal-body");
      if (!list.length) {{
        body.innerHTML = `<div style="text-align:center;color:var(--muted);padding:20px;">清單暫時未有貨品。</div>`;
        document.getElementById("modal-total").textContent = "";
        return;
      }}
      const totalSpend = list.reduce((acc, it) => acc + (it.bundle_total || it.effective_price), 0);
      const totalSave = list.reduce((acc, it) => acc + (it.max_saving_total || 0), 0);

      body.innerHTML = list.map(it => `
        <div class="modal-item">
          <div>
            <div><strong>[${{esc(it.store_label)}}]</strong> ${{esc(it.name)}}</div>
            <div style="color:var(--muted);font-size:0.8rem;margin-top:2px;">
              ${{esc(fmtCartLinePrice(it))}}
            </div>
          </div>
          <button class="btn-ghost" data-rm="${{esc(it.key)}}" type="button">移除</button>
        </div>
      `).join("");

      body.querySelectorAll("[data-rm]").forEach(btn => {{
        btn.onclick = () => {{
          delete cart[btn.dataset.rm];
          saveCart();
          renderCartModal();
          renderCards(DATA.stores[currentStore]);
        }};
      }});

      document.getElementById("modal-total").textContent =
        `共 ${{list.length}} 款 ｜ 總額 ${{fmtMoney(totalSpend)}}` +
        (totalSave > 0 ? `（慳 ${{fmtMoney(totalSave)}}）` : "");
    }}

    function buildCartCopyText() {{
      const list = Object.values(cart);
      const grouped = {{}};
      for (const it of list) {{
        (grouped[it.store_label] = grouped[it.store_label] || []).push(it);
      }}
      const shortDate = (DATA.date || "").slice(5).replace("-", "/");
      const lines = [`🛒 掃貨清單 (${{shortDate}})`];
      let totalSpend = 0;
      let totalSave = 0;
      for (const [storeLbl, items] of Object.entries(grouped)) {{
        lines.push(`\\n【${{storeLbl}}】`);
        for (const it of items) {{
          totalSpend += it.bundle_total || it.effective_price;
          totalSave += it.max_saving_total || 0;
          lines.push(`• ${{it.name}}｜${{fmtCartLinePrice(it)}}`);
        }}
      }}
      lines.push(`\\n總額 ${{fmtMoney(totalSpend)}}` + (totalSave > 0 ? `（慳 ${{fmtMoney(totalSave)}}）` : ""));
      return lines.join("\\n");
    }}

    function renderAll() {{
      const st = DATA.stores[currentStore];
      if (!st) return;
      syncChipsUI();
      renderStores();
      renderHeader(st);
      renderHeatPanel(st);
      renderTabs(st);
      renderCategorySelect(st);
      renderCards(st);
      renderCartDock();
    }}

    document.getElementById("search-input").addEventListener("input", e => {{
      searchQuery = e.target.value.trim();
      searchCatOnly = false;
      renderCards(DATA.stores[currentStore]);
    }});
    document.getElementById("cat-select").addEventListener("change", e => {{
      selectedCat = e.target.value;
      renderCards(DATA.stores[currentStore]);
    }});
    document.getElementById("sort-select").addEventListener("change", e => {{
      sortMode = e.target.value;
      renderCards(DATA.stores[currentStore]);
    }});

    document.getElementById("chip-single").onclick = () => {{
      onlySingleBuy = !onlySingleBuy;
      savePrefs();
      syncChipsUI();
      renderCards(DATA.stores[currentStore]);
    }};
    document.getElementById("chip-no-alcohol").onclick = () => {{
      hideAlcohol = !hideAlcohol;
      savePrefs();
      syncChipsUI();
      renderCards(DATA.stores[currentStore]);
    }};
    document.getElementById("chip-no-baby-pet").onclick = () => {{
      hideBabyPet = !hideBabyPet;
      savePrefs();
      syncChipsUI();
      renderCards(DATA.stores[currentStore]);
    }};
    document.getElementById("chip-kw-clear").onclick = () => {{
      activeKeyword = null;
      renderAll();
    }};
    document.getElementById("btn-toggle-heat").onclick = () => {{
      heatCollapsed = !heatCollapsed;
      savePrefs();
      renderHeatPanel(DATA.stores[currentStore]);
    }};

    document.getElementById("btn-open-modal").onclick = () => {{
      renderCartModal();
      document.getElementById("cart-modal").classList.add("open");
    }};
    document.getElementById("btn-close-modal").onclick = () => {{
      document.getElementById("cart-modal").classList.remove("open");
    }};
    document.getElementById("cart-modal").addEventListener("click", e => {{
      if (e.target.id === "cart-modal") {{
        document.getElementById("cart-modal").classList.remove("open");
      }}
    }});
    document.getElementById("btn-clear-cart").onclick = () => {{
      cart = {{}};
      saveCart();
      renderCards(DATA.stores[currentStore]);
    }};
    document.getElementById("btn-copy-cart").onclick = async () => {{
      const txt = buildCartCopyText();
      const btn = document.getElementById("btn-copy-cart");
      try {{
        await navigator.clipboard.writeText(txt);
        btn.textContent = "✅ 已複製！可直接貼去 WhatsApp / Notes";
        setTimeout(() => btn.textContent = "📋 一鍵複製清單（WhatsApp / Notes）", 2200);
      }} catch (_) {{
        prompt("複製以下掃貨清單：", txt);
      }}
    }};

    renderAll();
  </script>
</body>
</html>
"""


def write_static_site(
    output_html_path: str,
    store_results: Dict[str, Dict[str, Any]],
    default_store: str,
    store_labels: Dict[str, str],
    history_days: int,
    history_snapshot_count: int,
) -> str:
    payload = build_web_payload(
        store_results=store_results,
        default_store=default_store,
        store_labels=store_labels,
        history_days=history_days,
        history_snapshot_count=history_snapshot_count,
    )
    html_content = render_static_html(payload)
    parent = os.path.dirname(os.path.abspath(output_html_path))
    if parent:
        os.makedirs(parent, exist_ok=True)
    with open(output_html_path, "w", encoding="utf-8") as f:
        f.write(html_content)
    return output_html_path
