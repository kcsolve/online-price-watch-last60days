#!/usr/bin/env python3
"""
GitHub Pages 靜態網頁生成器（單檔自包含 HTML，零外部依賴）。
"""

from __future__ import annotations

import datetime as dt
import json
import os
from typing import Any, Dict, List, Optional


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


def _serialize_item(pa: Any, store_labels: Dict[str, str]) -> Dict[str, Any]:
    return {
        "code": pa.code,
        "name": pa.display_name,
        "cat1": pa.cat1,
        "cat2": pa.cat2,
        "cat3": pa.cat3 or pa.cat2,
        "shelf_price": round(pa.shelf_price, 2),
        "effective_price": round(pa.effective_price, 2),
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
        "score": round(pa.score, 1),
        "tags": pa.tags,
    }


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
            "stats": {
                "total": res["total_products"],
                "hist_lows": len(res["hist_lows"]),
                "unique_cheapest": len(res["unique_cheapest"]),
                "unit_champs": len(res["unit_champs"]),
                "bogo_gifts": len(res["bogo_gifts"]),
                "fake_promos": len(res["fake_promos"]),
            },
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
        "history_days": history_days,
        "history_snapshot_count": history_snapshot_count,
        "stores": stores_data,
    }


def render_static_html(payload: Dict[str, Any]) -> str:
    # 防止 </script> 破壞內嵌 JSON
    safe_json = json.dumps(payload, ensure_ascii=False).replace("</", "<\\/")
    date_str = payload.get("date", "")

    return f"""<!DOCTYPE html>
<html lang="zh-HK">
<head>
  <meta charset="utf-8" />
  <meta name="viewport" content="width=device-width, initial-scale=1" />
  <title>🛒 香港樓下超市每日必買精選 ({date_str})</title>
  <meta name="description" content="零儲存即時分析香港消委會網上價格一覽通與 data.gov.hk 歷史數據：單店必掃精選、破歷史低價、獨市最平、單位性價比王、買一送一及假減價防伏。" />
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
      max-width: 1080px;
      margin: 0 auto;
      padding: 18px 14px 48px;
    }}
    header {{
      background: var(--surface);
      border: 1px solid var(--border);
      border-radius: var(--radius);
      padding: 20px;
      box-shadow: var(--shadow);
      margin-bottom: 14px;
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
      font-size: 1.38rem;
      letter-spacing: -0.01em;
    }}
    .meta {{
      font-size: 0.85rem;
      color: var(--muted);
      margin-top: 4px;
    }}
    .pill-badge {{
      display: inline-flex;
      align-items: center;
      gap: 6px;
      font-size: 0.78rem;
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
      margin-top: 16px;
    }}
    .store-btn {{
      border: 1px solid var(--border);
      background: var(--surface-2);
      color: var(--text);
      padding: 8px 14px;
      border-radius: 999px;
      font-size: 0.9rem;
      font-weight: 600;
      cursor: pointer;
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
    .stats-grid {{
      display: grid;
      grid-template-columns: repeat(auto-fit, minmax(140px, 1fr));
      gap: 10px;
      margin-bottom: 14px;
    }}
    .stat-card {{
      background: var(--surface);
      border: 1px solid var(--border);
      border-radius: 12px;
      padding: 12px 14px;
      box-shadow: var(--shadow);
    }}
    .stat-label {{
      font-size: 0.78rem;
      color: var(--muted);
    }}
    .stat-val {{
      font-size: 1.35rem;
      font-weight: 800;
      margin-top: 2px;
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
      font-size: 0.86rem;
      font-weight: 600;
      cursor: pointer;
    }}
    .tab-btn.active {{
      background: var(--accent);
      border-color: var(--accent);
      color: #fff;
    }}
    .tab-btn .cnt {{
      opacity: 0.8;
      font-size: 0.78rem;
      margin-left: 4px;
    }}
    .filter-row {{
      display: flex;
      flex-wrap: wrap;
      gap: 10px;
    }}
    .filter-row input, .filter-row select {{
      flex: 1;
      min-width: 180px;
      padding: 9px 12px;
      border-radius: 10px;
      border: 1px solid var(--border);
      background: var(--surface-2);
      color: var(--text);
      font-size: 0.9rem;
    }}
    .tab-desc {{
      font-size: 0.84rem;
      color: var(--muted);
      margin: 10px 0 0;
    }}
    .cards {{
      display: grid;
      grid-template-columns: repeat(auto-fill, minmax(310px, 1fr));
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
    .card-top {{
      display: flex;
      justify-content: space-between;
      align-items: flex-start;
      gap: 8px;
    }}
    .cat-tag {{
      font-size: 0.75rem;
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
      font-size: 0.98rem;
      font-weight: 700;
      margin: 4px 0 0;
    }}
    .price-row {{
      display: flex;
      align-items: baseline;
      flex-wrap: wrap;
      gap: 8px;
    }}
    .eff-price {{
      font-size: 1.42rem;
      font-weight: 800;
      color: var(--accent);
    }}
    .shelf-price {{
      font-size: 0.86rem;
      color: var(--muted);
      text-decoration: line-through;
    }}
    .offer-pill {{
      font-size: 0.78rem;
      font-weight: 600;
      padding: 2px 8px;
      border-radius: 6px;
      background: rgba(217, 119, 6, 0.14);
      color: var(--warn);
    }}
    .reasons {{
      display: flex;
      flex-direction: column;
      gap: 5px;
      font-size: 0.83rem;
      border-top: 1px dashed var(--border);
      padding-top: 9px;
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
    .empty {{
      background: var(--surface);
      border: 1px solid var(--border);
      border-radius: var(--radius);
      padding: 36px 16px;
      text-align: center;
      color: var(--muted);
    }}
    footer {{
      margin-top: 28px;
      text-align: center;
      font-size: 0.8rem;
      color: var(--muted);
    }}
    footer a {{ color: var(--accent); text-decoration: none; }}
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

    <section class="stats-grid" id="stats-grid"></section>

    <section class="controls">
      <div class="tabs" id="tab-bar"></div>
      <div class="filter-row">
        <input type="search" id="search-input" placeholder="🔍 搜尋貨品、品牌或優惠（例：咖啡、紙巾、買1送1）…" />
        <select id="cat-select">
          <option value="">全部分類</option>
        </select>
      </div>
      <p class="tab-desc" id="tab-desc"></p>
    </section>

    <main id="cards-container"></main>

    <footer>
      資料來源：香港消委會「網上價格一覽通」開放數據（<code>pricewatch.json</code>）及香港政府 <code>data.gov.hk</code> 歷史檔案 API。<br />
      純靜態每日自動生成，無需資料庫或租用伺服器。實際售價及優惠以商戶門市／網店為準。
    </footer>
  </div>

  <script id="digest-data" type="application/json">{safe_json}</script>
  <script>
    const DATA = JSON.parse(document.getElementById("digest-data").textContent);

    const TAB_META = [
      {{ id: "overall", label: "⭐ 必掃總精選", desc: "綜合 #3 歷史低價、#4 贏第二平超市差距、#5 單位性價比與多買優惠折實價選出（已自動剔除假減價）。" }},
      {{ id: "hist_low", label: "🔥 破歷史低價", desc: "折實價低於或等於過去歷史抽樣最低價，且比平時中位價平至少 10%。" }},
      {{ id: "unique", label: "🏆 獨市最平", desc: "同全場「第二平」競爭超市比較仍明顯平一截，值得專登去呢間掃貨。" }},
      {{ id: "unit", label: "⚖️ 單位性價比王", desc: "自動換算每 100g / 100ml / 卷 / 片 單價，喺同類貨品中排第 1 名嘅性價比冠軍。" }},
      {{ id: "bogo", label: "🎁 買一送一／贈品", desc: "包含買 1 送 1、買 2 送 1、第 2 件 $1 及各類贈品特惠。" }},
      {{ id: "fake", label: "⚠️ 防伏假減價", desc: "標有促銷優惠，但折實價仍 ≥ 過去歷史中位價嘅貨品，買之前記得睇清楚！" }}
    ];

    const savedStore = localStorage.getItem("hk_pw_store");
    let currentStore = (savedStore && DATA.stores[savedStore]) ? savedStore : DATA.default_store;
    let currentTab = "overall";
    let searchQuery = "";
    let selectedCat = "";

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

    function renderHeaderAndStats(st) {{
      document.documentElement.style.setProperty("--accent", st.accent);
      document.getElementById("page-title").textContent = `🛒【${{st.label}}】每日樓下超市必買精選`;
      document.getElementById("page-meta").textContent =
        `更新時間：${{DATA.generated_at}} ｜ 掃描 ${{st.stats.total}} 件貨品`;
      document.getElementById("hist-badge").textContent =
        DATA.history_snapshot_count > 0
          ? `🕰️ 已對比過去 ${{DATA.history_days}} 日（${{DATA.history_snapshot_count}} 個官方歷史快照）`
          : `⚡ 即時格價模式（未載入歷史快照）`;

      const stats = [
        {{ label: "🔥 破歷史低價", val: st.stats.hist_lows }},
        {{ label: "🏆 獨市最平", val: st.stats.unique_cheapest }},
        {{ label: "⚖️ 單位性價比冠軍", val: st.stats.unit_champs }},
        {{ label: "🎁 買一送一／贈品", val: st.stats.bogo_gifts }},
        {{ label: "⚠️ 偵測假減價（防伏）", val: st.stats.fake_promos }},
      ];
      document.getElementById("stats-grid").innerHTML = stats.map(s => `
        <div class="stat-card">
          <div class="stat-label">${{s.label}}</div>
          <div class="stat-val">${{s.val}}</div>
        </div>
      `).join("");
    }}

    function renderTabs(st) {{
      const bar = document.getElementById("tab-bar");
      bar.innerHTML = TAB_META.map(t => {{
        const count = (st.tabs[t.id] || []).length;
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
      const items = st.tabs[currentTab] || [];
      const cats = [...new Set(items.map(i => i.cat1).filter(Boolean))].sort();
      const sel = document.getElementById("cat-select");
      sel.innerHTML = `<option value="">全部分類（${{items.length}} 件）</option>` +
        cats.map(c => `<option value="${{esc(c)}}" ${{c === selectedCat ? "selected" : ""}}>${{esc(c)}}</option>`).join("");
    }}

    function renderCards(st) {{
      const container = document.getElementById("cards-container");
      let items = st.tabs[currentTab] || [];

      if (selectedCat) {{
        items = items.filter(i => i.cat1 === selectedCat);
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

      if (!items.length) {{
        container.innerHTML = `<div class="empty">暫時未有符合條件嘅貨品，試下切換其他分頁或清除搜尋關鍵字。</div>`;
        return;
      }}

      container.innerHTML = `<div class="cards">` + items.map((item, idx) => {{
        const shelfHtml = item.effective_price < item.shelf_price
          ? `<span class="shelf-price">${{fmtMoney(item.shelf_price)}}</span>`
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

        return `
          <article class="card">
            <div>
              <div class="card-top">
                <span class="cat-tag">${{esc(item.cat3 || item.cat1 || "綜合")}}</span>
                <span class="rank-num">#${{idx + 1}}</span>
              </div>
              <div class="prod-name">${{esc(item.name)}}</div>
            </div>
            <div>
              <div class="price-row">
                <span class="eff-price">${{fmtMoney(item.effective_price)}}</span>
                ${{shelfHtml}}
                ${{offerHtml}}
              </div>
            </div>
            ${{reasons.length ? `<div class="reasons">${{reasons.join("")}}</div>` : ""}}
          </article>
        `;
      }}).join("") + `</div>`;
    }}

    function renderAll() {{
      const st = DATA.stores[currentStore];
      if (!st) return;
      renderStores();
      renderHeaderAndStats(st);
      renderTabs(st);
      renderCategorySelect(st);
      renderCards(st);
    }}

    document.getElementById("search-input").addEventListener("input", e => {{
      searchQuery = e.target.value.trim();
      renderCards(DATA.stores[currentStore]);
    }});
    document.getElementById("cat-select").addEventListener("change", e => {{
      selectedCat = e.target.value;
      renderCards(DATA.stores[currentStore]);
    }});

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
