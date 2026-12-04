# 參考的 GitHub 專案與採用內容

步驟五參考了 10 個 SMC／ICT／回測專案。**沒有複製任何程式碼**：所有偵測邏輯都依本專案的資料結構
（`Bar`、`Pivot`、`shapes`）自行重寫。其中 6 個專案沒有授權條款（預設保留所有權利），只參考其公開的概念定義；
4 個為 MIT 授權，也一樣只取概念。

| 專案 | 授權 | 採用的內容 | 落在哪裡 |
|---|---|---|---|
| [joshyattridge/smart-money-concepts](https://github.com/joshyattridge/smart-money-concepts) | MIT | FVG 定義與「合併連續缺口」、等高等低分組（多個轉折歸成一個流動性水位）、前一時段高低點 | `fvg.py`、`liquidity.py` |
| [Khaymat/pyvsmc](https://github.com/Khaymat/pyvsmc) | MIT | 無未來函數原則（轉折確認延遲、截斷後結果不變的測試）、FVG 的 CE 50% 與 IFVG、OB 失效轉破壞塊、溢價折價與 OTE 0.618／0.705／0.786 | `structure.py`、`fvg.py`、`order_blocks.py`、`premium_discount.py`、`tests/test_smc.py` |
| [Yousuf6273/smc-backtester](https://github.com/Yousuf6273/smc-backtester) | 無 | 最完整的「標準定義」：BOS／CHoCH 依趨勢區分、每個轉折只突破一次、位移 K（實體 ≥ k×ATR）、OB 必須伴隨位移、IFVG 與破壞塊的角色互換、以 ATR 為容許差的等高等低、掃蕩＝影線穿過但收盤收回 | `structure.py`、`order_blocks.py`、`liquidity.py` |
| [jwaang/auto-ict](https://github.com/jwaang/auto-ict) | 無 | 位移偵測、IFVG、破壞塊、OTE、各概念「共振」計分的想法（OB 標註是否伴隨 FVG） | `order_blocks.py`（OB+FVG）、`fvg.py` |
| [cayao2012/ICT-bot](https://github.com/cayao2012/ICT-bot) | 無 | 「掃流動性 → 位移 → FVG」的順序觀念，以及 IFVG（收盤穿越缺口）作為進場區 | `fvg.py`、`liquidity.py` 的掃蕩標記 |
| [MoAbdullahi/smc-backtest](https://github.com/MoAbdullahi/smc-backtest) | 無 | 以收盤確認 CHoCH、OTE 62–79%；其回測修正清單（不用尚未收完的 K）印證本專案「只用已完成 K」的做法 | `structure.py`、`premium_discount.py` |
| [lin-r0987765/mnq-backtest](https://github.com/lin-r0987765/mnq-backtest) | 無（Pine 檔標 MPL-2.0） | 盤中 VWAP ± 標準差通道、開盤區間（ORB） | `vwap.py`（改成台指期日盤／夜盤各自累計） |
| [fredlines/Backtest-project](https://github.com/fredlines/Backtest-project) | MIT | 三 K 缺口的邊界定義與最小缺口過濾；研究結論：單獨 FVG 沒有方向優勢 | `fvg.py` 的最小缺口參數、README 提醒 |
| [confiooo/do-order-blocks-work](https://github.com/confiooo/do-order-blocks-work) | MIT | 教科書 OB 定義（BOS 前最後一根反向 K）與嚴謹檢驗：OB 對方向沒有預測力，只標出波動較大的時刻 | README 提醒 |
| [jmahana16/fibonacci-backtest-monte-carlo](https://github.com/jmahana16/fibonacci-backtest-monte-carlo) | 無 | 0.618 回撤策略的回測結論（期望值為負）；蒙地卡羅風險分析與本程式「純看圖」定位無關，未採用 | README 提醒 |

未採用：各專案的下單、券商連線（IBKR、TopstepX）、回測引擎、參數最佳化與蒙地卡羅模組——本程式定位是看圖輔助，不下單。
