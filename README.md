# 美台政商連動波段看板 (`us-tw-political-swing`)

依據《美國政商數據與台股對接交易系統規格書 v2.4》建置的獨立跨市場波段戰情網站，採 **GitHub Pages（前端 PWA）＋ GitHub Actions（Python 美股爬蟲）＋ Google Apps Script（台股/風控運算）＋ Google 試算表（資料庫）＋ LINE 標籤推播** 架構，**零伺服器費用**。

---

## 一、 已為你建好的 Google 試算表

- **試算表名稱**：`美台政商數據與台股對接交易資料庫`
- **連結**：[開啟 Google 試算表](https://docs.google.com/spreadsheets/d/11jFVJ1bQDt4kqOUUrCv_vnPWrjqLss2v29YISyyiysM/edit)
- **已預填分頁**：`Config`、`Mapping_Matrix`（含 4 大模組 14 檔台股映射）、`US_Signals`、`TW_Watchlist_Daily`、`Positions`、`Trade_Log`、`Scraper_Health`、`Weekly_Reports`。

---

## 二、 4 步驟上線教學

### 步驟 1：貼上 GAS 後端並部署 Web App
1. 打開上述 Google 試算表，點擊上方選單 **擴充功能 → Apps Script**。
2. 將 [`gas/Code.gs`](gas/Code.gs) 全部內容複製貼上覆蓋原本的 `Code.gs`並儲存。
3. 回到試算表 `Config` 分頁，填入你的：
   - `LINE_CHANNEL_ACCESS_TOKEN`（可沿用盤後零股同一組）
   - `LINE_USER_ID`（可沿用盤後零股同一組）
   - （建議修改）`ACCESS_PIN`（預設 `2400`）與 `INGEST_TOKEN`（預設 `ustw-sync-2026-secret`）
4. 在 Apps Script 右上角點擊 **部署 → 新增部署作業 → 網頁應用程式（Web App）**：
   - 執行身分：**我（Me）**
   - 誰可以存取：**任何人（Anyone）**
5. 複製產生的 **Web App 網址（`.../exec`）**，並在 Apps Script 函式選單執行一次 `setupTriggers`（首次會跳授權視窗，點進階 → 允許）。
6. 建議在 Apps Script 手動執行一次 `runTaiwanDailyScan` 與 `syncMonthlyRevenue`，立即把台股日線與月營收寫入試算表。

### 步驟 2：建立獨立 GitHub Repo 並設定 Actions Secrets
1. 在 GitHub 建立一個新 Repository（例如 `us-tw-political-swing`），將本資料夾所有檔案推送上去。
2. 前往該 Repo 的 **Settings → Secrets and variables → Actions**，新增兩個 Repository Secrets：
   - `GAS_WEB_APP_URL`：步驟 1 複製的 `.../exec` 網址
   - `INGEST_TOKEN`：與試算表 `Config` 分頁 `INGEST_TOKEN` 相同的字串
3. 到 **Actions** 頁籤手動點一次 `Sync US Political & Institutional Signals` → **Run workflow**，驗證美股爬蟲成功寫入 `US_Signals`。

### 步驟 3：啟用 GitHub Pages
1. 前往 Repo 的 **Settings → Pages**，Source 選擇 `Deploy from a branch` → `main` / `/ (root)` 儲存。
2. 將產生的 GitHub Pages 網址填回試算表 `Config` 分頁的 `WEB_APP_URL`。

### 步驟 4：打開網頁連線
1. 打開你的新 GitHub Pages 網址，點擊右上角 **「⚙️ 連線 / PIN」**，貼上 **GAS Web App 網址** 與 **PIN 碼**，即可開始使用！
