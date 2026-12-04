# shape_funtion：台指期本機看盤程式

用富果行情 API 即時監控台指期近月，在 5 分、10 分、60 分 K 上疊加型態、訂單塊、斐波那契、支撐壓力等分析圖層。純看圖輔助，不下單。

## 進度

| 步驟 | 內容 | 狀態 |
|---|---|---|
| 一 | 資料層：近月判斷、歷史回補、即時成交、1 分 → 5/10/60 分 K 合成 | ✅ 完成 |
| 二 | 看盤程式骨架（Lightweight Charts） | ✅ 完成 |
| 三 | 分析模組（訂單塊、斐波那契、支撐壓力、型態） | ✅ 完成 |
| 四 | 圖層開關、參數與設定存檔 | ✅ 完成 |

## 最簡單：下載 exe（Windows）

到 [Releases 的 latest](https://github.com/wakin61043/shape_funtion/releases/tag/latest) 下載 `TXChart.exe`，
放到桌面雙擊即可，不需要裝 Python。

- 第一次執行會在黑色視窗請你貼上富果 API 金鑰，存在 `%USERPROFILE%\.txchart\.env`，之後不再詢問；
  直接按 Enter 則用示範資料開啟。
- 看盤畫面用 Chrome 開啟；黑色視窗顯示連線狀態，關掉它（或關掉看盤視窗 10 秒後）程式就結束。
- 每次 main 分支更新，GitHub 會自動在 Windows 上重新打包並更新這個下載。
- Windows 第一次開啟未簽章的程式可能跳出 SmartScreen，按「其他資訊 → 仍要執行」。

## 從原始碼安裝

需要 Python 3.10 以上（Windows／Mac 皆可）。

```bash
python -m venv .venv
# Windows: .venv\Scripts\activate    Mac: source .venv/bin/activate
pip install -e ".[dev]"
copy .env.example .env      # Mac: cp .env.example .env，再填入 FUGLE_API_KEY
```

## 使用

```bash
python -m txchart app               # 開啟看盤視窗（Windows 用 .venv\Scripts\python）
python -m txchart app --demo        # 不需金鑰，用隨機資料預覽畫面
python -m txchart contract          # 顯示目前近月合約
python -m txchart verify --days 5   # 合成的 5/10/60 分 K 與富果官方 K 逐根比對
python -m txchart watch --tf 5      # 盤中即時列印 5 分 K 更新
```

## 設計重點

- **時段切段**：日盤 08:45–13:45、夜盤 15:00–05:00，多分鐘 K 以各盤開盤時間為錨點
  （60 分 K 日盤為 08:45、09:45 … 12:45）。收盤集合競價（13:45:00／05:00:00）併入最後一根。
- **近月合約**：從富果 `intraday/tickers` 取 TXF 月份合約，選最近到期者；結算日 13:30 後自動換下一月。
  K 線使用單一合約資料，不做連續月拼接。
- **回補與即時**：先訂閱 WebSocket `trades`（日盤＋夜盤），成交暫存；接著用歷史 API 抓過去 1 分 K、
  盤中 API 抓今天，再把暫存成交補上。進行中的那一分鐘以即時成交重建，避免重複計量。
  斷線會自動重連並回補今天的 1 分 K；重送的成交依序號去重。
- **給看盤程式的介面**：`MarketDataService.store`（`CandleStore`）提供 `bars(tf)`、
  `subscribe(fn(tf, bar, is_new))`（只更新最後一根）、`subscribe_reset(fn)`（啟動／換月時整批重畫）。

## 看盤視窗

`app` 會在本機啟動一個只對 127.0.0.1 開放的小伺服器，並用 Chrome 的 app 模式開一個獨立視窗
（沒有網址列和分頁，只有看盤畫面；找不到 Chrome 會印出網址讓你自行開啟）。關閉視窗 10 秒後程式自動結束。

- 上方：合約、最新價、相對上一盤收盤的漲跌（紅漲綠跌）、週期切換、連線狀態與台北時間
- 週期切換：按鈕或鍵盤 1／2／3／4 對應 1、5、10、60 分，選擇會被記住
- 滑鼠移到 K 棒上，左上角顯示該根開高低收量
- 圖表元件為 TradingView Lightweight Charts™ 5.2.1（Apache 2.0），已內附於 `txchart/web/vendor/`，不需連 CDN

## 分析圖層

上方的「訂單塊／斐波那契／支撐壓力／型態」可以任意勾選並列顯示。按「⚙ 分析設定」打開右側面板，
可以調整每個圖層的參數（每項都有範圍與說明），或按「恢復預設」。

所有設定（週期、開啟的圖層、參數）自動存在 `%USERPROFILE%\.txchart\settings.json`
（Mac：`~/.txchart/settings.json`），下次開啟沿用；檔案壞掉會自動改用預設值。參數目前所有週期共用。
分析只用已完成的 K 棒（最後一根不算），每出現一根新 K 才重算，圖形不會一直跳。
多空顏色維持紅多綠空。

| 圖層 | 規則（預設參數） |
|---|---|
| 訂單塊 | 收盤突破前一個已確認轉折高點時，取「前一轉折低點到突破這根」之間最低的陰線為多方 OB；空方對稱。收盤穿越 OB 另一側即失效並隱藏。轉折左右各 5 根，各方向最多 4 個 |
| 斐波那契 | 最近 120 根的最高與最低點，依先後判斷上升或下降波段，畫 0～1 回撤位，0.5 與 0.618 以黃色強調 |
| 支撐壓力 | 最近 400 根的轉折點，價差在 0.6 倍 ATR 內的歸為同一區，至少觸及 2 次；顯示觸及次數最多的 5 區，現價上方為壓力（橘）、下方為支撐（藍） |
| 型態 | 雙頂／雙底、頭肩頂／頭肩底。兩肩（兩頂）價差在 ATR 容許範圍內；收盤突破頸線標「成立」，之前標「成形中」；同一段走勢只保留一個型態 |

新增分析只要在 `txchart/analysis/` 寫一個 `shapes(bars, **params)` 並加進 `MODULES`。

## 已知限制

- 程式啟動當下那一分鐘，訂閱前已發生的成交不會算進該分鐘的量（下一分鐘起完全正確）。
- 國定假日未特別處理；查無資料時富果回 404，程式視為空資料。
- 富果歷史 K API 目前為 BETA，分 K 資料從 2017-06 起。
