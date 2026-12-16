# Smart Food AI V9.16 — 手機網頁公開版

本資料夾為 ESP32 宿舍智慧食品到期提醒盒的手機網頁原始碼範例。此公開版不包含私人 Netlify 站名、API 金鑰、BLE 驗證密碼或實際食品庫存。公開 GitHub 並不代表 AI 網站可以開放任意訪客使用。

## 檔案

- `public/index.html`：手機網頁（BLE 庫存管理、關燈、料理推薦）
- `public/pwa/`：Web App manifest 和圖示
- `netlify/functions/ai-generate.mjs`：AI 生成料理驗證與 Gemini 呼叫
- `netlify/functions/ai-health.mjs`：受保護的 AI 診斷功能
- `netlify.toml`：部署路徑設定（以本資料夾為 base directory）

## 使用與部署

1. 手機 BLE 功能需使用支援 Web Bluetooth 的手機瀏覽器，例如 Android Chrome，透過 HTTPS 開啟。另須具備對應 ESP32 韌體與自行設定的 BLE 驗證密碼。
2. 若要部署自己的 AI 網站，先在 Netlify 建立私人專案或啟用 team login protection，將 base directory 設為 `smart_food_mobile`。
3. 將以下三個檔案中的 `YOUR_NETLIFY_SITE` 改為您**自己的** Netlify 子網域名稱（不含 `.netlify.app`）：`public/index.html`、`netlify/functions/ai-generate.mjs`、`netlify/functions/ai-health.mjs`。預設佔位名稱刻意無法啟用正式雲端 AI。
4. 在 Netlify 的安全環境變數設定中加入您自己的 `GEMINI_API_KEY`；不要把金鑰填入程式或提交到 GitHub。
5. 保留後端的登入驗證、同源檢查與速率限制；不要為了開放公開 GitHub 而移除驗證。一般公開網站或僅 basic password protection 的網站不能提供此版本所需的 `context.user`。
6. 實際部署後需以自己的 Netlify 帳戶與 ESP32 測試，並確認所使用的 Gemini 模型、額度和網頁功能。

## 公開版變更

- 將作者私人 Netlify 網址改為待設定佔位名稱。
- 保留 AI 生成原本的登入、同源、速率限制、資料檢查及 LED_OFF BLE 操作。
- AI 健康檢查加入私人站點登入與速率限制。
- 此資料夾未包含本機 Python 伺服器與 USB 後端；這部分需要額外相依檔案。
- 靜態檔案、JavaScript 語法及基本離線安全檢查已完成；尚未在新站點部署或連接真實 ESP32。
