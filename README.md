# shape_funtion：台指期本機看盤程式

用富果行情 API 即時監控台指期近月，在 5 分、10 分、60 分 K 上疊加型態、訂單塊、斐波那契、支撐壓力等分析圖層。純看圖輔助，不下單。

## 進度

| 步驟 | 內容 | 狀態 |
|---|---|---|
| 一 | 資料層：近月判斷、歷史回補、即時成交、1 分 → 5/10/60 分 K 合成 | ✅ 完成 |
| 二 | 看盤程式骨架（Lightweight Charts） | ✅ 完成 |
| 三 | 分析模組（訂單塊、斐波那契、支撐壓力、型態） | 待辦 |
| 四 | 圖層開關、參數與設定存檔 | 待辦 |

## 安裝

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

## 已知限制

- 程式啟動當下那一分鐘，訂閱前已發生的成交不會算進該分鐘的量（下一分鐘起完全正確）。
- 國定假日未特別處理；查無資料時富果回 404，程式視為空資料。
- 富果歷史 K API 目前為 BETA，分 K 資料從 2017-06 起。
