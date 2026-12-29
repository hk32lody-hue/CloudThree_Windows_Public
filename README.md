# Cloud Three for Windows

**v1.0 公開版 · Windows 11 x64 · Python 3.13 · 繁體中文**

Cloud Three 是一款實驗性桌面工具，用於核對三筆由你指定的 Codex 雲端對話。工具會查詢當次帳戶可見的已封存與未封存清單，比對標題、更新時間與對話識別碼。若只想檢查比對結果，可在唯讀畫面選「清空並返回」。

[下載 Windows 公開版 ZIP](./CloudThree_Windows_v1.0_Public.zip) · [完整使用說明](./CloudThree/使用說明.txt) · [瀏覽完整原始碼](https://github.com/hk32lody-hue/CloudThree_Windows_Public/tree/main/CloudThree) · [主程式 main.py](./CloudThree/main.py)

> [!WARNING]
> **最後確認一次，程式就會依序嘗試永久刪除全部三筆。** 每筆送出前不會再跳出確認視窗。按「停止後續」只能阻止尚未送出的請求。部分成功時，先前完成的操作無法復原。
>
> 若無法排除附屬或關聯對話，請停在唯讀階段。雲端服務可能沒有列出所有關聯項目。

## 快速開始

1. 安裝 [Python 3.13 Windows 64 位元標準版](https://www.python.org/downloads/windows/)，保留 Tcl/Tk 元件。
2. 將 ZIP **全部解壓縮**，開啟 `CloudThree` 資料夾，按兩下 `Start.cmd`。
3. 先選 **「離線演練」**。不必填表或登入，就可以用三筆虛構目標和一筆保留項目練習確認與取消。

## 原始碼導覽

從 [主程式 main.py](./CloudThree/main.py) 開始，可以看到表單、離線演練與最後確認視窗。想追蹤一筆對話如何通過核對，可接著閱讀 [engine.py](./CloudThree/engine.py) 的 `scan`、`approve` 與 `execute`。

| 功能 | 原始碼 |
| --- | --- |
| Windows 啟動與桌面介面 | [Start.cmd](./CloudThree/Start.cmd) · [main.py](./CloudThree/main.py) |
| 輸入驗證、目標比對與逐筆複查 | [engine.py](./CloudThree/engine.py) |
| 登入授權與元件準備 | [access.py](./CloudThree/access.py) · [deps.py](./CloudThree/deps.py) |
| 雲端請求與回應解析 | [cloud.py](./CloudThree/cloud.py) · [wire.py](./CloudThree/wire.py) |
| 離線測試入口 | [Test.cmd](./CloudThree/Test.cmd) · [check.py](./CloudThree/check.py) |
| 表單、介面與流程測試 | [test_selection.py](./CloudThree/test_selection.py) · [test_ui.py](./CloudThree/test_ui.py) · [test_engine.py](./CloudThree/test_engine.py) · [test_flow.py](./CloudThree/test_flow.py) |
| 登入、元件與資料格式測試 | [test_access.py](./CloudThree/test_access.py) · [test_deps.py](./CloudThree/test_deps.py) · [test_wire.py](./CloudThree/test_wire.py) |

## 核對自己的對話

公開版不預填個人對話。每次啟動都由你輸入三筆目標，資料只供當次操作使用。只處理你有權管理的對話。

| 欄位 | 填寫方式 |
| --- | --- |
| 完整對話標題 | 逐字輸入三個不同標題。重名或僅大小寫、全半形不同時會停止核對。 |
| 原更新時間 | 使用台北時間，格式為 `YYYY-MM-DD HH:MM`。 |
| 原對話私人網址 | 第一筆必填，其餘可選填。請直接從原對話複製，勿使用分享連結或手動拼接網址。 |

選「登入並唯讀掃描」後，先閱讀授權說明，再於瀏覽器登入對應的個人帳戶與工作區。核對標題、時間、封存狀態與完整 UUID。若程式提示時間已變動，須補充原對話私人網址。無須事先取消封存。

**本版只能整組處理三筆。** 若服務沒有提供標題、找不到唯一目標、清單與單筆資料不同，或偵測到不相容的專案或分支關係，程式會鎖定刪除。可見的 Codex 資料不一定涵蓋 ChatGPT 網頁上的所有聊天。

### 確認與中止

- 只有三筆都通過核對、且確定沒有附屬對話時，才勾選三列與聲明，輸入 `只刪除這三筆`，再按「檢視最後確認」。最後視窗預設為「否」。
- 掃描結果有效 10 分鐘。開啟最後確認後最多 5 分鐘，且不延長原先的期限。
- 每筆送出後會重新查詢該 UUID 並重讀兩份清單。若結果不明、連線中斷或清單有額外變動，程式就會停止，不自動重送。請回原帳戶逐筆確認。
- 核對範圍限於可見清單與單筆查詢結果，無法證明伺服器已清除所有副本。

## 隱私與連線

表單內容不寫入設定檔或操作報表。私人網址只在本機解析與核對，線上查詢使用對話識別碼。請勿把含對話標題、私人網址、帳戶資料或登入憑證的截圖貼到公開議題。

首次線上操作會先徵求同意，再準備 Codex CLI `0.180.0`、grpcio `1.76.0` 與 typing_extensions `4.15.0`。程式會檢查元件的 SHA-256，下載快取位於 `%LOCALAPPDATA%\CloudThree\Packages`。登入使用隔離的暫時環境。請只在官方登入頁輸入帳戶資料。

## 測試與檔案驗證

按兩下 `Test.cmd` 可執行離線測試。本版在 Windows 通過 **62 項離線測試**，涵蓋表單驗證、目標比對、封存狀態、模擬操作與異常中止。測試未連線至真實帳戶。這是獨立開發的工具，雲端介面與可用權限仍可能變動。

在下載資料夾開啟 PowerShell，可核對下載的公開版 ZIP。

```powershell
Get-FileHash -LiteralPath .\CloudThree_Windows_v1.0_Public.zip -Algorithm SHA256
```

```text
9f8e26452dc85e59db234bd4dc2662e82298687f3deacd58bd843cc95f0cb8ee
```
