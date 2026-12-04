# 🛒 香港「樓下超市」每日必買精選（零儲存自動推送 + GitHub Pages 靜態網頁）

直接串接消委會「網上價格一覽通」官方開放數據（`pricewatch.json`）與香港政府 `data.gov.hk` 歷史檔案 API，**無需資料庫、無需租用伺服器、零第三方套件**，每日自動：
1. 推送個人化單店精選至 **Telegram Bot / Discord / Email**；
2. 生成並發布免費 **GitHub Pages 互動式靜態網頁**（支援全部 9 間超市即時切換、搜尋、分類過濾及深色模式）。

## 核心功能

以**你常去嘅樓下超市（#6）**為中心，結合三重輔助分析：

1. **🔥 歷史低價 & 踢爆假減價（#3）**：從 `data.gov.hk` Historical Archive API 即時抽樣過去 90 日歷史快照，計算中位價與最低價，標記「破歷史新低」並自動剔除折實價仍 ≥ 平時中位數嘅「假減價」。
2. **🏆 獨市最平（#4）**：計算目標超市與**全場第二平競爭超市**嘅實際折實價差，只推真正值得專登去買嘅獨市平貨。
3. **⚖️ 同類單位性價比王（#5）**：自動解析商品名稱內嘅容量／重量／數量（`ml`、`L`、`g`、`kg`、`卷`、`片`、`隻` 及多件裝如 `85克 x 5`），計出每 100g / 100ml / 卷單價並喺同類貨品中排名。
4. **🎁 買一送一／多買折實價解析**：自動將「買 1 件送 1 件」、「買 2 件 $20」、「買 2 件慳 $5」、「第 2 件 $1」、「第 2 件半價」換算成真實折實單價。

---

## 本機試跑（只需 Python 3.9+）

```bash
# 睇惠康今日精選 + 生成本機靜態網頁（包含全部 9 間超市供切換）
python3 pricewatch_digest.py --stores WELLCOME --output-html site/index.html --web-all-stores --dry-run

# 生成後直接用瀏覽器打開 site/index.html 預覽
open site/index.html

# 快速模式（跳過歷史對比，約 1 秒完成）
python3 pricewatch_digest.py --stores PARKNSHOP --output-html site/index.html --web-all-stores --no-history --dry-run
```

支援超市代碼：`WELLCOME`（惠康）、`PARKNSHOP`（百佳）、`JASONS`（Market Place）、`AEON`、`MANNINGS`（萬寧）、`WATSONS`（屈臣氏）、`DCHFOOD`（大昌食品）、`LUNGFUNG`（龍豐）、`SASA`（莎莎）。

---

## 免費自動化部署（GitHub Actions + GitHub Pages）

本專案已內置 [.github/workflows/daily_deals.yml](.github/workflows/daily_deals.yml)，預設排程如下：
- **每日 11:30 HKT**：靜音刷新 GitHub Pages 靜態網頁（唔發通知）
- **每日 17:30 HKT**：刷新網頁並發送 Telegram / Discord / Email 推送（放工掃貨前，且覆蓋 80%+ 消委會更新時間）

### 步驟 1：開啟 GitHub Pages（唔使租 server）
1. Push 程式碼到 GitHub。
2. 進入 repo 嘅 **Settings → Pages**。
3. 喺 **Build and deployment → Source** 揀選 **GitHub Actions**。
4. 去 **Actions** 頁手動執行一次 **Daily Supermarket Deals & GitHub Pages**，約 1 分鐘後即可喺 `https://<你的用戶名>.github.io/<repo名>/` 睇到每日更新嘅互動網頁！

### 步驟 2（可選）：設定自動推送渠道
喺 repo 嘅 **Settings → Secrets and variables → Actions** 加入任意你想用嘅憑證（參考 [.env.example](.env.example)，未填嘅渠道會自動略過，且推送訊息底部會自動附上你嘅 GitHub Pages 網址）：

| 渠道 | 需要 Secrets |
| :--- | :--- |
| **Telegram Bot** | `TELEGRAM_BOT_TOKEN`、`TELEGRAM_CHAT_ID` |
| **Discord Webhook** | `DISCORD_WEBHOOK_URL` |
| **Email (SMTP)** | `SMTP_HOST`、`SMTP_PORT`（預設 `587`）、`SMTP_USER`、`SMTP_PASS`、`EMAIL_TO`（可選 `EMAIL_FROM`） |

亦可以喺 **Variables** 設 `TARGET_STORES`（例如 `WELLCOME,PARKNSHOP`）自訂每日推送嘅樓下超市。

---

> 備註：原專案舊版 Ruby 爬蟲 [scraper.rb](scraper.rb) 已原樣保留作參考。
