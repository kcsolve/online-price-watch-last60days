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
from typing import Any, Dict, List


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
    return {
        "code": pa.code,
        "name": pa.display_name,
        "cat1": pa.cat1,
        "cat2": pa.cat2,
        "cat3": pa.cat3 or pa.cat2,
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
    建立去重壓縮嘅全店貨品索引，支援瀏覽器即時搜尋任何貨品（唔止 Top 35）。
    每項格式：[code, name, cat1, cat3, unit_label, {store_code: [eff, shelf, min_qty, offer_zh, unit_price, hist_med, flags]}]
    flags bitmask: 1=is_hist_low, 2=is_fake_promo
    """
    merged: Dict[str, List[Any]] = {}
    for code, res in store_results.items():
        for pa in res.get("all_analyses", []):
            entry = merged.get(pa.code)
            if entry is None:
                entry = [
                    pa.code,
                    pa.display_name,
                    pa.cat1,
                    pa.cat3 or pa.cat2,
                    pa.unit.display_label.replace("每", "") if pa.unit else "",
                    {},
                ]
                merged[pa.code] = entry
            flags = (1 if pa.is_hist_low else 0) | (2 if pa.is_fake_promo else 0)
            entry[5][code] = [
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
      padding: 16px 14px 96px;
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
      {{ id: "unit", label: "⚖️ 單位性價比王", desc: "自動換算每 100g / 100ml / 卷 / 片 單價（已計入多件裝倍數），同類排第 1 名。" }},
      {{ id: "bogo", label: "🎁 買一送一／贈品", desc: "包含買 1 送 1、買 2 送 1、第 2 件 $1 及各類贈品特惠。" }},
      {{ id: "fake", label: "⚠️ 防伏假減價", desc: "標有促銷優惠，但折實價仍 ≥ 過去歷史中位價嘅貨品，買之前記得睇清楚！" }},
      {{ id: "all", label: "🔎 全店查價", desc: "即時搜尋該超市全部收錄貨品（含各店比價、多件裝折實價及歷史中位價）。" }}
    ];

    const savedStore = localStorage.getItem("hk_pw_store");
    let currentStore = (savedStore && DATA.stores[savedStore]) ? savedStore : DATA.default_store;
    let currentTab = "overall";
    let searchQuery = "";
    let selectedCat = "";
    let sortMode = "default";

    const prefs = JSON.parse(localStorage.getItem("hk_pw_prefs") || "{{}}");
    let onlySingleBuy = !!prefs.onlySingleBuy;
    let hideAlcohol = !!prefs.hideAlcohol;
    let hideBabyPet = !!prefs.hideBabyPet;

    // Shopping list persisted in localStorage: key = store::code
    let cart = JSON.parse(localStorage.getItem("hk_pw_cart") || "{{}}");

    function savePrefs() {{
      localStorage.setItem("hk_pw_prefs", JSON.stringify({{ onlySingleBuy, hideAlcohol, hideBabyPet }}));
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
      return "$" + Number(v).toFixed(1);
    }}

    function buildAllStoreItems(storeCode) {{
      const out = [];
      for (const row of DATA.catalog) {{
        const [code, name, cat1, cat3, unitLabel, storeMap] = row;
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
          code, name, cat1, cat3,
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
          renderAll();
        }});
      }});
    }}

    function renderHeader(st) {{
      document.documentElement.style.setProperty("--accent", st.accent);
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
        const count = t.id === "all" ? st.total : (st.tabs[t.id] || []).length;
        const active = t.id === currentTab ? "active" : "";
        return `<button class="tab-btn ${{active}}" data-tab="${{t.id}}">${{t.label}}<span class="cnt">(${{count}})</span></button>`;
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

    function applyFiltersAndSort(rawItems) {{
      let items = rawItems.slice();

      if (selectedCat) {{
        items = items.filter(i => i.cat1 === selectedCat);
      }}
      if (onlySingleBuy) {{
        items = items.filter(i => (i.min_qty || 1) === 1);
      }}
      if (hideAlcohol) {{
        items = items.filter(i => !(i.cat1 || "").includes("酒"));
      }}
      if (hideBabyPet) {{
        items = items.filter(i => {{
          const txt = `${{i.cat1 || ""}} ${{i.cat3 || ""}} ${{i.name || ""}}`;
          return !/嬰兒|奶粉|尿片|寵物|貓糧|狗糧/.test(txt);
        }});
      }}
      if (searchQuery) {{
        const q = searchQuery.toLowerCase();
        items = items.filter(i =>
          (i.name || "").toLowerCase().includes(q) ||
          (i.offer_text || "").toLowerCase().includes(q) ||
          (i.cat1 || "").toLowerCase().includes(q) ||
          (i.cat3 || "").toLowerCase().includes(q)
        );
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

      return items;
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

    function renderCards(st) {{
      const container = document.getElementById("cards-container");
      const hintEl = document.getElementById("search-hint");
      const rawItems = getItemsForTab(currentStore, currentTab);
      const filtered = applyFiltersAndSort(rawItems);

      // 若喺「全店查價」未輸入關鍵字，先顯示頭 60 件避免 DOM 過重
      const cap = (currentTab === "all" && !searchQuery && !selectedCat) ? 60 : 120;
      const items = filtered.slice(0, cap);

      if (searchQuery && currentTab !== "all") {{
        hintEl.style.display = "flex";
        hintEl.innerHTML = `<span>喺目前分頁搵到 <b>${{filtered.length}}</b> 件符合「${{esc(searchQuery)}}」</span>
          <button class="link-btn" id="btn-jump-all" type="button">改為搜尋【${{esc(st.label)}}】全店 ${{st.total}} 件貨品 →</button>`;
        document.getElementById("btn-jump-all").onclick = () => {{
          currentTab = "all";
          selectedCat = "";
          renderTabs(st);
          renderCategorySelect(st);
          renderCards(st);
        }};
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
        const offerHtml = item.offer_text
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
              ${{it.min_qty > 1 ? `買 ${{it.min_qty}} 件共 ${{fmtMoney(it.bundle_total)}}（平均 ${{fmtMoney(it.effective_price)}}/件）` : fmtMoney(it.effective_price)}}
              ${{it.offer_text ? ` ｜ ${{esc(it.offer_text)}}` : ""}}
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
        (totalSave > 0 ? ` ｜ 預計慳 ${{fmtMoney(totalSave)}}` : "");
    }}

    function buildCartCopyText() {{
      const list = Object.values(cart);
      const grouped = {{}};
      for (const it of list) {{
        (grouped[it.store_label] = grouped[it.store_label] || []).push(it);
      }}
      const lines = [`🛒 今日掃貨清單 (${{DATA.date}})`];
      let totalSpend = 0;
      let totalSave = 0;
      for (const [storeLbl, items] of Object.entries(grouped)) {{
        lines.push(`\\n【${{storeLbl}}】`);
        for (const it of items) {{
          totalSpend += it.bundle_total || it.effective_price;
          totalSave += it.max_saving_total || 0;
          const qtyStr = it.min_qty > 1
            ? `買${{it.min_qty}}件共$${{it.bundle_total.toFixed(1)}} (平均$${{it.effective_price.toFixed(1)}}/件)`
            : `$${{it.effective_price.toFixed(1)}}`;
          const offStr = it.offer_text ? ` [${{it.offer_text}}]` : "";
          lines.push(`- ${{it.name}} — ${{qtyStr}}${{offStr}}`);
        }}
      }}
      lines.push(`\\n預計總額：$${{totalSpend.toFixed(1)}}` + (totalSave > 0 ? `（預計慳 $${{totalSave.toFixed(1)}}）` : ""));
      return lines.join("\\n");
    }}

    function renderAll() {{
      const st = DATA.stores[currentStore];
      if (!st) return;
      syncChipsUI();
      renderStores();
      renderHeader(st);
      renderTabs(st);
      renderCategorySelect(st);
      renderCards(st);
      renderCartDock();
    }}

    document.getElementById("search-input").addEventListener("input", e => {{
      searchQuery = e.target.value.trim();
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
