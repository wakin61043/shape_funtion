# shape_funtion：台指期本機看盤程式

用富果行情 API 即時監控台指期近月，在 1／5／10／15／60 分 K 與日／週／月 K 上疊加型態、訂單塊、斐波那契、支撐壓力等分析圖層，
並內建 00631L 的「下單匣」試算。純看圖與試算輔助，不會下單。

## 進度

| 步驟 | 內容 | 狀態 |
|---|---|---|
| 一 | 資料層：近月判斷、歷史回補、即時成交、1 分 → 5/10/60 分 K 合成 | ✅ 完成 |
| 二 | 看盤程式骨架（Lightweight Charts） | ✅ 完成 |
| 三 | 分析模組（訂單塊、斐波那契、支撐壓力、型態） | ✅ 完成 |
| 四 | 圖層開關、參數與設定存檔 | ✅ 完成 |
| 網頁版 | 手機版面、加到主畫面、密碼登入、雲端一鍵部署 | ✅ 完成 |
| 五 | SMC/ICT 圖層：市場結構、FVG、流動性、溢價折價／OTE、VWAP；訂單塊加位移過濾與破壞塊（見 [docs/SMC_SOURCES.md](docs/SMC_SOURCES.md)） | ✅ 完成 |
| 六 | 15 分 K、日／週／月 K；均線 MA 5/10/20/60/120/240（可開關、改顏色粗細） | ✅ 完成 |
| 七 | 手動繪圖工具、最佳五檔＋成交明細（可調大小）、配色（深色／克萊茵藍＋黃／淺色） | ✅ 完成 |
| 八 | 下單匣：00631L 總金額、2% 停利價、1% 停損價（含手續費與證交稅） | ✅ 完成 |

## TradingView 版

同樣的分析圖層也有 TradingView Pine Script 版（指標＋可回測的策略），貼進 Pine 編輯器就能用，見 [tradingview/README.md](tradingview/README.md)。

## 最簡單：下載 exe（Windows）

到 [Releases 的 latest](https://github.com/wakin61043/shape_funtion/releases/tag/latest) 下載 `TXChart.exe`，
放到桌面雙擊即可，不需要裝 Python。

- 第一次執行會在黑色視窗請你貼上富果 API 金鑰，存在 `%USERPROFILE%\.txchart\.env`，之後不再詢問；
  直接按 Enter 則用示範資料開啟。
- 看盤畫面用 Chrome 開啟；黑色視窗顯示連線狀態，關掉它（或關掉看盤視窗 10 秒後）程式就結束。
- 每次 main 分支更新，GitHub 會自動在 Windows 上重新打包並更新這個下載。
- Windows 第一次開啟未簽章的程式可能跳出 SmartScreen，按「其他資訊 → 仍要執行」。

## 手機看盤（網頁版）

看盤程式會變成一個網頁，手機用瀏覽器打開、輸入密碼就能看，版面會依手機直放／橫放自動調整，
也可以「加到主畫面」當成 App 開。有兩種放法：

| | 放在自己電腦（電腦常開的人推薦） | 放在雲端 Render |
|---|---|---|
| 電腦要開著 | 要 | 不用 |
| 打開速度 | 立刻 | 15 分鐘沒人看會休眠，喚醒約 1 分鐘 |
| 手機怎麼連 | Cloudflare Tunnel（需要網域）或 Tailscale | 直接開網址 |

**金鑰安全**：富果金鑰只存在跑程式的那台機器（你的電腦或 Render 的設定），不在 GitHub、也不會送到網頁上，
手機只拿得到 K 棒和圖層。網頁版一定要設登入密碼（至少 8 個字），沒設就不會啟動；登入一次後手機記住一年，
猜錯密碼每次都會延遲回應。這台電腦自己開的看盤視窗不用登入。

### 方式一：放在自己電腦

**1. 讓看盤程式常駐**（在 `TXChart.exe` 所在資料夾開「命令提示字元」）

```
TXChart.exe serve
```

第一次會請你設定手機登入密碼（存在 `%USERPROFILE%\.txchart\.env`）。這個黑色視窗要保持開著；
電腦上想看盤，照樣雙擊 `TXChart.exe`，它會直接連到常駐的程式，不會多開一條富果連線。

想要開機自動啟動：

```
TXChart.exe startup            :: 取消：TXChart.exe startup --remove
```

Windows 防火牆若跳出詢問，用 Cloudflare Tunnel 的話可以按取消（通道走本機，不需要開放）。

**2a. 手機連線：Cloudflare Tunnel（網域放在 Cloudflare 上）**

1. 電腦安裝 cloudflared：命令提示字元執行 `winget install --id Cloudflare.cloudflared`
2. Cloudflare 後台 **Networking → Tunnels → Create Tunnel**，取名（例如 txchart），環境選 Windows。
3. 畫面會給一行 `cloudflared.exe service install <一長串 token>`，用「以系統管理員身分執行」的命令提示字元貼上執行；
   之後 cloudflared 會以 Windows 服務常駐、開機自動啟動。Tunnel 狀態變成 Healthy 後按 Continue。
4. 在這個 Tunnel 的 **Routes → Add route → Published application**：
   - Hostname：子網域自取（例如 `tx`），網域選你的網域
   - Service URL：`http://localhost:8765`
5. 手機打開 `https://tx.你的網域`，輸入密碼。

（不用網域的 trycloudflare 快速通道不能用：網址每次都變，而且不支援即時推送，K 棒不會跳。）

**2b. 手機連線：Tailscale（沒有網域時）**

1. 電腦和手機都安裝 [Tailscale](https://tailscale.com/download)，用同一個帳號登入（個人免費）。
2. 電腦命令提示字元執行 `tailscale serve --bg 8765`，它會印出一個 `https://電腦名稱.xxxx.ts.net` 網址。
3. 手機開著 Tailscale，打開那個網址、輸入密碼。只有你登入 Tailscale 的裝置連得到。

### 方式二：放在雲端 Render（免費、不用信用卡）

1. 按這個按鈕：[![Deploy to Render](https://render.com/images/deploy-to-render-button.svg)](https://render.com/deploy?repo=https://github.com/wakin61043/shape_funtion)
2. 用 GitHub 帳號註冊／登入 Render。
3. 填兩個值：`FUGLE_API_KEY`（富果 API 金鑰）、`TXCHART_PASSWORD`（手機登入密碼，至少 8 個字）。
4. 按 **Deploy Blueprint**，等 3～5 分鐘，Render 會給一個網址，例如 `https://txchart-xxxx.onrender.com`。

免費方案 15 分鐘沒人看會休眠，下次打開約 1 分鐘喚醒並自動回補 K 棒；畫面開著時不會休眠。
主機重啟後設定檔會清空，但手機會記住你的週期、圖層與參數，打開時自動補回。main 分支更新時會自動重新部署。

### 加到手機主畫面

- **iPhone**：Safari 下方「分享」→「加入主畫面」
- **Android**：Chrome 右上「⋮」→「加到主畫面」或「安裝應用程式」

電腦和雲端同時開，是同一把金鑰的兩條即時連線；若富果限制連線數造成其中一邊一直斷線，關掉其中一邊即可。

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
python -m txchart contract          # 顯示商品 FITXN*1 目前對應的近月合約
python -m txchart verify --days 5   # 合成的 5/10/15/60 分 K、日 K（日盤／夜盤）與富果官方 K 逐根比對
python -m txchart watch --tf 5      # 盤中即時列印 5 分 K 更新（--tf D 看日 K）
python -m txchart serve             # 網頁版伺服器（手機／雲端用，需設定 TXCHART_PASSWORD）
python -m txchart serve --window    # 同上，並在這台電腦開看盤視窗
python -m txchart startup           # Windows：開機自動啟動網頁版
python -m txchart serve --demo      # 網頁版用隨機資料預覽
```

## 設計重點

- **時段切段**：日盤 08:45–13:45、夜盤 15:00–05:00，多分鐘 K 以各盤開盤時間為錨點
  （60 分 K 日盤為 08:45、09:45 … 12:45）。收盤集合競價（13:45:00／05:00:00）併入最後一根。
- **商品 FITXN\*1**：台指期近月、日夜盤合併（同 XQ／三竹的 FITXN\*1）。富果沒有這個代碼，所以歷史 1 分 K 用富果近月連續
  `contractMonth=1!`（日盤＋夜盤，換月前後各用當時的近月），即時成交與今日盤中資料用目前近月合約：從富果
  `intraday/tickers` 取 TXF 月份合約，選最近到期者；結算日 13:30 後自動換下一月。滑鼠停在左上角商品名稱可看目前合約。
  分 K 使用單一合約資料，不做連續月拼接。
- **日／週／月 K**：歷史用富果歷史日 K（近月連續 `1!`，日盤從 2010 年、夜盤從 2017-05 起；富果不做換月價差調整，
  換月日可能有跳空），第一次背景下載後快取在 `~/.txchart/daily_history.json`，之後每次只補最近兩週。
  富果最後一個交易日起改用 1 分 K 合成，盤中即時跳動。日 K 以交易日為單位（夜盤歸隔天，週五夜盤歸週一）；
  預設含夜盤（FITXN\*1 全盤：前一晚夜盤併入隔天日 K），設定可關掉改成只算日盤（與期交所、富果日 K 相同）。
  週 K 以週一、月 K 以 1 日為時間，由日 K 合成。
- **回補與即時**：先訂閱 WebSocket `trades`（日盤＋夜盤），成交暫存；接著用歷史 API 抓過去 1 分 K、
  盤中 API 抓今天，再把暫存成交補上。進行中的那一分鐘以即時成交重建，避免重複計量。
  斷線會自動重連並回補今天的 1 分 K；重送的成交依序號去重。
- **給看盤程式的介面**：`MarketDataService.store`（`CandleStore`）提供 `bars(tf)`、
  `subscribe(fn(tf, bar, is_new))`（只更新最後一根）、`subscribe_reset(fn)`（啟動／換月時整批重畫）。

## 看盤視窗

`app` 會在本機啟動一個只對 127.0.0.1 開放的小伺服器，並用 Chrome 的 app 模式開一個獨立視窗
（沒有網址列和分頁，只有看盤畫面；找不到 Chrome 會印出網址讓你自行開啟）。關閉視窗 10 秒後程式自動結束。

- 上方：合約、最新價、相對上一盤收盤的漲跌（紅漲綠跌）、週期切換、連線狀態與台北時間
- 週期切換：1、5、10、15、60 分與日、週、月 K；按鈕或數字鍵 1～8 依序對應畫面上的按鈕，選擇會被記住。
  不用的週期可以在設定面板「K 線週期」取消勾選，按鈕就會隱藏
- 均線：設定面板「均線（MA）」有 MA 5、10、20、60、120、240，各自可開關、選顏色、粗細 1～4px；
  以目前週期的收盤價計算簡單移動平均，左上角顯示各均線數值
- 滑鼠移到 K 棒上，左上角顯示該根開高低收量
- 配色：設定面板「配色」可選深色（預設）、克萊茵藍＋黃、淺色
- ✏ 繪圖：左側工具列有趨勢線、射線、延伸線、水平線、水平射線、垂直線、平行通道、矩形、斐波那契回撤、文字，
  另有磁吸（吸附到 K 棒開高低收）、顏色、線寬、刪除選取與全部清除。選工具後在圖上點起點、終點（也可按住拖曳；
  平行通道第三點決定寬度）；游標模式點圖形可選取、拖曳移動或拉端點，Delete 刪除、Esc 取消，雙擊文字／水平線可改文字。
  繪圖以（時間, 價格）記錄，所有週期共用，存在設定檔裡
- ▤ 五檔明細：右側上方「最佳五檔」（買賣各五檔與委買委賣比），下方「成交明細」（最近 100 筆，紅＝外盤、綠＝內盤）。
  資料來自富果 WebSocket books／trades 頻道；拖曳中間與左側的分隔線可調整高度、寬度（記在這台裝置的瀏覽器）。
  手機上預設收起，按 ▤ 打開後顯示在 K 線下方
- 圖表元件為 TradingView Lightweight Charts™ 5.2.1（Apache 2.0），已內附於 `txchart/web/vendor/`，不需連 CDN

## 分析圖層

各圖層（訂單塊、市場結構、FVG 缺口、流動性、溢價折價、VWAP、斐波那契、支撐壓力、型態）的開關都在「⚙ 分析設定」面板裡，可以任意勾選並列顯示，
也可以調整每個圖層的參數（每項都有範圍與說明），或按「恢復預設」。

所有設定（週期、開啟的圖層、參數）自動存在 `%USERPROFILE%\.txchart\settings.json`
（Mac：`~/.txchart/settings.json`），下次開啟沿用；檔案壞掉會自動改用預設值。參數目前所有週期共用。
分析只用已完成的 K 棒（最後一根不算），每出現一根新 K 才重算，圖形不會一直跳。
多空顏色維持紅多綠空。

| 圖層 | 規則（預設參數） |
|---|---|
| 訂單塊 | 收盤突破前一個已確認轉折高點時，取「前一轉折低點到突破這根」之間最低的陰線為多方 OB；空方對稱。突破段要有一根實體 ≥ 1 倍 ATR 的位移 K 才算；推升段留下同向 FVG 標「OB+FVG」。收盤穿越 OB 另一側即失效，改顯示為角色互換的「破壞塊」（多方 OB 變壓力），直到收盤再穿回。轉折左右各 5 根，各方向最多 4 個 |
| 市場結構 | 收盤突破最近已確認的轉折點：順勢叫 BOS（虛線）、逆勢叫 CHoCH（實線、趨勢轉變），每個轉折只算一次；轉折點標 HH/HL/LH/LL，最右邊標目前結構多／空 |
| FVG 缺口 | 三根 K 的缺口（≥ 0.3 倍 ATR）。影線回補部分會縮小、完全回補即消失；收盤穿過整個缺口變成反向的 IFVG（虛線框）。虛線為缺口 50%（CE）。各方向最多 3 個 |
| 流動性 | 轉折高（低）點相差 0.25 倍 ATR 內歸為等高 EQH／等低 EQL（紫色虛線），被影線越過即標「已掃」；影線刺破轉折點但收盤收回標「掃高／掃低」；另畫上一盤（日盤／夜盤）最高最低 |
| 溢價折價 | 最近一段已確認波段：上半部溢價區、下半部折價區、50% EQ；OTE 0.618～0.786（黃框）與 0.705 甜蜜點。價格突破波段後自動延伸或反轉 |
| VWAP | 日盤、夜盤各自從開盤累計的成交量加權均價，加 ±1σ、±2σ 通道；開盤前 30 分鐘高低框為開盤區間 |
| 斐波那契 | 最近 120 根的最高與最低點，依先後判斷上升或下降波段，畫 0～1 回撤位，0.5 與 0.618 以黃色強調 |
| 支撐壓力 | 最近 400 根的轉折點，價差在 0.6 倍 ATR 內的歸為同一區，至少觸及 2 次；顯示觸及次數最多的 5 區，現價上方為壓力（橘）、下方為支撐（藍） |
| 型態 | 雙頂／雙底、頭肩頂／頭肩底。兩肩（兩頂）價差在 ATR 容許範圍內；收盤突破頸線標「成立」，之前標「成形中」；同一段走勢只保留一個型態 |

回測研究提醒：清單中幾個 repo 的嚴謹回測（confiooo/do-order-blocks-work、fredlines/Backtest-project、
jmahana16/fibonacci-backtest-monte-carlo、MoAbdullahi/smc-backtest）都發現訂單塊、FVG、0.618 回撤「單獨使用」
沒有扣成本後的優勢。這些圖層定位為看圖輔助，請搭配自己的判斷與風控。

新增分析只要在 `txchart/analysis/` 寫一個 `shapes(bars, **params)` 並加進 `MODULES`。

## 下單匣（00631L）

按上方「下單匣」（手機為「下單」），選做多（先買後賣）或做空（先賣後買），輸入價格與張數，立刻算出三個數字：

| 項目 | 算法 |
|---|---|
| 總金額 | 張數 × 1000 × 價格，加上買賣兩邊手續費與證交稅（以同價沖銷估算） |
| 停利價 | 扣掉手續費與證交稅後，淨賺達到成交金額 2% 的價格（做多往上、做空往下，取最接近進場價的那一檔） |
| 停損價 | 連同手續費與證交稅，虧損不超過成交金額 1% 的價格（做多往下、做空往上） |

費用：手續費 0.1425% × 2.8 折（買賣各收、無條件捨去、單筆最低 20 元）、00631L 賣出證交稅 0.1%；
ETF 跳動單位 50 元以下 0.01、以上 0.05（2026-11 制度）。計算在 `txchart/orderbox.py`，
API 為 `GET /api/order/quote?price=30&lots=5&side=long`（做空 `side=short`）。只試算，不會送出任何委託。
做空需要「先賣後買」現沖資格，漲停鎖死沖不掉時會有券差。

## 已知限制

- 程式啟動當下那一分鐘，訂閱前已發生的成交不會算進該分鐘的量（下一分鐘起完全正確）。
- 國定假日未特別處理；查無資料時富果回 404，程式視為空資料。
- 富果歷史 K API 目前為 BETA，分 K 資料從 2017-06 起。
