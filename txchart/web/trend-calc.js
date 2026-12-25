/* Supertrend 與 McGinley Dynamic 的計算（純函式）：看盤程式與歷史模擬交易共用，也可在 node 測試。
   算法照使用者提供的 TradingView 指令碼：
   - Supertrend（Pine v4）：中價 hl2 ± 倍數 × ATR。多頭時下軌只往上移、空頭時上軌只往下移，
     收盤跌破下軌轉空、站上上軌轉多；轉向那根標 Buy／Sell。ATR 預設用 RMA（ta.atr），可改用 TR 的簡單平均。
   - McGinley Dynamic（Pine v6）：MG = 前值 + (收盤 − 前值) ÷ (n × (收盤 ÷ 前值)^4)，
     第一個值用 n 期 EMA（前 n 根簡單平均起算）。 */
const TXTREND = (() => {
  // ---- Supertrend -----------------------------------------------------------
  function stBlank(len) {
    const a = () => new Array(len).fill(null);
    return { tr: a(), atr: a(), up: a(), dn: a(), trend: new Array(len).fill(1) };
  }

  // 算第 i 根（需要 0..i−1 已經算好）。rma=true 用 Wilder ATR，false 用 TR 的 n 期簡單平均
  function stAt(h, l, c, i, n, mult, rma, s) {
    // 第一根沒有前收：TR＝高−低（ta.atr 的作法）；簡單平均版的 tr 在第一根是 na
    s.tr[i] = i === 0 ? h[0] - l[0] : Math.max(h[i] - l[i], Math.abs(h[i] - c[i - 1]), Math.abs(l[i] - c[i - 1]));
    let atr = null;
    if (rma) {
      if (i === n - 1) {
        let sum = 0;
        for (let k = 0; k < n; k++) sum += s.tr[k];
        atr = sum / n;
      } else if (i >= n) atr = (s.atr[i - 1] * (n - 1) + s.tr[i]) / n;
    } else if (i >= n) {
      let sum = 0;
      for (let k = i - n + 1; k <= i; k++) sum += s.tr[k];
      atr = sum / n;
    }
    s.atr[i] = atr;
    const prevTrend = i > 0 ? s.trend[i - 1] : 1;
    if (atr === null) { s.up[i] = null; s.dn[i] = null; s.trend[i] = prevTrend; return; }
    const src = (h[i] + l[i]) / 2;
    const upRaw = src - mult * atr, dnRaw = src + mult * atr;
    const up1 = i > 0 && s.up[i - 1] !== null ? s.up[i - 1] : upRaw;
    const dn1 = i > 0 && s.dn[i - 1] !== null ? s.dn[i - 1] : dnRaw;
    const pc = i > 0 ? c[i - 1] : null;
    s.up[i] = pc !== null && pc > up1 ? Math.max(upRaw, up1) : upRaw;
    s.dn[i] = pc !== null && pc < dn1 ? Math.min(dnRaw, dn1) : dnRaw;
    s.trend[i] = prevTrend === -1 && c[i] > dn1 ? 1 : prevTrend === 1 && c[i] < up1 ? -1 : prevTrend;
  }

  function supertrend(h, l, c, n, mult, rma = true) {
    const s = stBlank(c.length);
    for (let i = 0; i < c.length; i++) stAt(h, l, c, i, n, mult, rma, s);
    return s;
  }

  // 第 i 根畫哪條線：多頭畫下軌（支撐），空頭畫上軌（壓力）；signal 1＝Buy、−1＝Sell
  function stLine(s, i) {
    if (s.up[i] === null) return null;
    const t = s.trend[i];
    const signal = i > 0 && s.up[i - 1] !== null && t !== s.trend[i - 1] ? t : 0;
    return { trend: t, value: t === 1 ? s.up[i] : s.dn[i], signal };
  }

  // ---- McGinley Dynamic -----------------------------------------------------
  function mgAt(c, i, n, mg) {
    if (i > 0 && mg[i - 1] !== null) {
      const prev = mg[i - 1];
      mg[i] = prev + (c[i] - prev) / (n * Math.pow(c[i] / prev, 4));
    } else if (i === n - 1) {
      let sum = 0;
      for (let k = 0; k < n; k++) sum += c[k];
      mg[i] = sum / n;
    } else mg[i] = null;
  }

  function mcginley(c, n) {
    const mg = new Array(c.length).fill(null);
    for (let i = 0; i < c.length; i++) mgAt(c, i, n, mg);
    return mg;
  }

  return { supertrend, stAt, stBlank, stLine, mcginley, mgAt };
})();

if (typeof module !== 'undefined' && module.exports) module.exports = TXTREND;
