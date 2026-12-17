# Smart Food AI V10.10 — 電腦本機公開版

本資料夾搭配 Smart Food AI V9.16 ESP32 韌體，提供電腦端 BLE 網頁、庫存日期篩選及本機 Gemini AI 料理生成。公開版已移除原作者專用的 Chrome App ID 與資料夾路徑。原本的網頁 HTML、AI 料理邏輯及 PWA 圖示保留。

## 環境

- Windows 10/11、Python 3（建議 Python 3.11 或更新版）
- 支援 Web Bluetooth 的 Chrome 瀏覽器（實際支援依裝置而異）
- ESP32 對應韌體與自設 BLE 驗證密碼
- 自己的 Gemini API 金鑰

在此資料夾開啟 CMD，安裝 Python 相依套件：

```cmd
py -m pip install -r requirements.txt
```

## 啟動

1. 執行 `Start_SmartFood_v10_10.cmd`。
2. 首次使用時，在不顯示字元的提示欄輸入自己的 Gemini API 金鑰；不要分享金鑰或寫入程式。按 Enter 後以 Windows DPAPI 保護並儲存在自己的 `%LOCALAPPDATA%\SmartFoodAI_Public\gemini_key.dpapi`，與作者原版設定分開。
3. 瀏覽器開啟 `http://127.0.0.1:8001`；需要時依網頁連接 ESP32 BLE，輸入自己的驗證密碼。
4. 結束使用時於 CMD 按 Ctrl+C。因為使用 8001 埠，不要同時啟動另一份同埠伺服器。

更換本公開版金鑰：

```cmd
Start_SmartFood_v10_10.cmd --reset-key
```

## 選用：獨立桌面捷徑

先完成上述首次金鑰設定並停止 CMD 伺服器，再執行：

```cmd
py smart_food_desktop.pyw --install
```

此命令只會建立新的 `Smart Food AI Public V10.10` 桌面捷徑；如已存在就停止，不會改寫任何現有捷徑。桌面模式優先使用 Chrome App 視窗（不需事先安裝特定 PWA），找不到 Chrome 時改用預設瀏覽器。隱藏伺服器可從同一份資料夾執行以下指令停止：

```cmd
py smart_food_desktop.pyw --stop
```

## 安全性與限制

- Python AI 伺服器僅綁定 127.0.0.1，POST 端點保留 Host 與 Origin 檢查。
- 維持原本 AI 冷卻機制、食材驗證、日期篩選及 BLE 關燈功能；AI 產生的食譜仍需人工確認。
- 公開版不包含私人庫存、真實驗證碼或 API 金鑰。不需將本機 DPAPI 檔案提交到 GitHub。
- 本版本不包含較早期 USB V0.6 備用伺服器及其相關程式，因此以 8001 本機 Gemini 網頁為主。
- 已完成程式語法及離線 HTTP/庫存測試；Windows DPAPI、捷徑建立、實際 Gemini 和 ESP32 藍牙尚須在使用者自己的裝置上確認。
