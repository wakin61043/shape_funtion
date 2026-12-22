/* Supertrend 與 McGinley Dynamic：畫在主圖上的兩條趨勢線，參數與顏色可在「設定」調整。
   算法照使用者提供的 TradingView 指令碼：
   - Supertrend（Pine v4）：中價 hl2 ± 倍數 × ATR。多頭時下軌只往上移、空頭時上軌只往下移，
     收盤跌破下軌轉空、站上上軌轉多；轉向那根標 Buy／Sell。ATR 預設用 RMA（ta.atr），可改用 TR 的簡單平均。
   - McGinley Dynamic（Pine v6）：MG = 前值 + (收盤 − 前值) ÷ (n × (收盤 ÷ 前值)^4)，
     第一個值用 n 期 EMA（前 n 根簡單平均起算）。
   計算放在 TXTREND（純函式，可在 node 測試），畫圖部分只在瀏覽器執行。 */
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

if (typeof module !== 'undefined' && module.exports) {
  module.exports = TXTREND;
} else {
  (() => {
    const tx = window.txchart;
    const { chart, LWC, candles } = tx;
    const PF = { type: 'price', precision: 1, minMove: 0.1 };

    let st = null, mg = null; // 設定
    let arr = [], H = [], L = [], C = [];
    const index = new Map();
    let sst = TXTREND.stBlank(0), mgv = [];

    // 顏色加透明度（#rrggbb → rgba）
    const alpha = (hex, a) => {
      const n = parseInt(hex.slice(1), 16);
      return `rgba(${(n >> 16) & 255}, ${(n >> 8) & 255}, ${n & 255}, ${a})`;
    };

    // ---- Supertrend 底色：K 棒中心價（ohlc4）與趨勢線之間塗色，跟 TradingView 的 Highlighter 一樣 ----
    class Highlight {
      constructor() { this.pts = []; this.view = { renderer: () => this.renderer, zOrder: () => 'bottom' }; this.renderer = { draw: (t) => this.draw(t) }; }
      attached(p) { this.req = p.requestUpdate; }
      detached() { this.req = null; }
      paneViews() { return [this.view]; }
      set(pts) { this.pts = pts; if (this.req) this.req(); }
      draw(target) {
        if (!st || !st.on || !st.highlight || !this.pts.length) return;
        const ts = chart.timeScale();
        const range = ts.getVisibleLogicalRange();
        if (!range) return;
        const from = Math.max(Math.floor(range.from) - 1, 0), to = Math.min(Math.ceil(range.to) + 1, this.pts.length - 1);
        target.useMediaCoordinateSpace(({ context: ctx }) => {
          const fill = { 1: alpha(st.up_color, 0.12), '-1': alpha(st.dn_color, 0.12) };
          for (let i = Math.max(from, 1); i <= to; i++) {
            const a = this.pts[i - 1], b = this.pts[i];
            if (!a || !b || a.trend !== b.trend) continue; // 轉向那段不塗（線也在那裡斷開）
            const xa = ts.logicalToCoordinate(i - 1), xb = ts.logicalToCoordinate(i);
            const ya1 = candles.priceToCoordinate(a.mid), ya2 = candles.priceToCoordinate(a.value);
            const yb1 = candles.priceToCoordinate(b.mid), yb2 = candles.priceToCoordinate(b.value);
            if ([xa, xb, ya1, ya2, yb1, yb2].some((v) => v === null)) continue;
            ctx.fillStyle = fill[b.trend];
            ctx.beginPath();
            ctx.moveTo(xa, ya1); ctx.lineTo(xb, yb1); ctx.lineTo(xb, yb2); ctx.lineTo(xa, ya2);
            ctx.closePath();
            ctx.fill();
          }
        });
      }
    }
    const hl = new Highlight();
    candles.attachPrimitive(hl);

    let upLine = null, dnLine = null, buyMarks = null, sellMarks = null, mgLine = null;

    function ensureSt() {
      if (upLine) return;
      const opt = { priceLineVisible: false, lastValueVisible: false, crosshairMarkerVisible: false, priceFormat: PF };
      upLine = chart.addSeries(LWC.LineSeries, opt);
      dnLine = chart.addSeries(LWC.LineSeries, opt);
      // Buy 標在多頭線、Sell 標在空頭線上（那根 K 兩條線各自有值）
      buyMarks = LWC.createSeriesMarkers(upLine, []);
      sellMarks = LWC.createSeriesMarkers(dnLine, []);
    }
    function teardownSt() {
      if (!upLine) return;
      chart.removeSeries(upLine); chart.removeSeries(dnLine);
      upLine = dnLine = buyMarks = sellMarks = null;
      hl.set([]);
    }
    function ensureMg() {
      if (mgLine) return;
      mgLine = chart.addSeries(LWC.LineSeries, {
        priceLineVisible: false, lastValueVisible: false, crosshairMarkerVisible: false, priceFormat: PF,
      });
    }
    function teardownMg() {
      if (!mgLine) return;
      chart.removeSeries(mgLine);
      mgLine = null;
    }

    const round = (v) => Number(v.toFixed(tx.digits));
    // 第 i 根在多頭／空頭線上的資料點；不是那個方向就放空白點。
    // 圖表元件會把空白點兩側連起來，所以一段趨勢的最後一點設成透明（線段顏色取起點），線就在轉向處斷開（同 plot.style_linebr）
    function stPoints(i) {
      const time = arr[i].time;
      const p = TXTREND.stLine(sst, i);
      if (!p) return [{ time }, { time }];
      const pt = { time, value: round(p.value) };
      const next = i + 1 < arr.length ? sst.trend[i + 1] : p.trend;
      if (next !== p.trend) pt.color = 'transparent';
      return p.trend === 1 ? [pt, { time }] : [{ time }, pt];
    }
    function hlPoint(i) {
      const p = TXTREND.stLine(sst, i);
      if (!p) return null;
      const b = arr[i];
      return { trend: p.trend, value: p.value, mid: (b.open + b.high + b.low + b.close) / 4 };
    }
    function setMarkers() {
      const out = [];
      for (let i = 0; i < arr.length; i++) {
        const p = TXTREND.stLine(sst, i);
        if (!p || !p.signal) continue;
        const buy = p.signal === 1;
        out.push({
          time: arr[i].time, price: p.value,
          position: buy ? 'atPriceBottom' : 'atPriceTop',
          shape: st.signals ? (buy ? 'arrowUp' : 'arrowDown') : 'circle',
          color: buy ? st.up_color : st.dn_color,
          text: st.signals ? (buy ? 'Buy' : 'Sell') : '',
          size: st.signals ? 1 : 0.5,
        });
      }
      buyMarks.setMarkers(out.filter((m) => m.position === 'atPriceBottom'));
      sellMarks.setMarkers(out.filter((m) => m.position === 'atPriceTop'));
    }

    function drawSt() {
      if (!st) return;
      if (!st.on) { teardownSt(); return; }
      ensureSt();
      upLine.applyOptions({ color: st.up_color, lineWidth: st.width });
      dnLine.applyOptions({ color: st.dn_color, lineWidth: st.width });
      sst = TXTREND.supertrend(H, L, C, st.period, st.mult, st.rma);
      const ups = [], dns = [], pts = [];
      for (let i = 0; i < arr.length; i++) {
        const [u, d] = stPoints(i);
        ups.push(u); dns.push(d); pts.push(hlPoint(i));
      }
      upLine.setData(ups); dnLine.setData(dns);
      setMarkers();
      hl.set(pts);
    }
    function drawMg() {
      if (!mg) return;
      if (!mg.on) { teardownMg(); return; }
      ensureMg();
      mgLine.applyOptions({ color: mg.color, lineWidth: mg.width });
      mgv = TXTREND.mcginley(C, mg.period);
      const out = [];
      for (let i = 0; i < arr.length; i++) if (mgv[i] !== null) out.push({ time: arr[i].time, value: round(mgv[i]) });
      mgLine.setData(out);
    }
    function redraw() { drawSt(); drawMg(); tx.refreshLegend(); }

    tx.onReload.push((tf, bars) => {
      arr = bars.slice();
      H = arr.map((b) => b.high); L = arr.map((b) => b.low); C = arr.map((b) => b.close);
      index.clear();
      arr.forEach((b, i) => index.set(b.time, i));
      redraw();
    });
    tx.onBars.push((tf, list) => {
      for (const b of list) {
        const last = arr[arr.length - 1];
        let i, added = false;
        if (last && b.time === last.time) i = arr.length - 1;
        else if (!last || b.time > last.time) { i = arr.push(b) - 1; index.set(b.time, i); added = true; }
        else continue; // 舊 K 被修正：主程式會整批重載
        arr[i] = b; H[i] = b.high; L[i] = b.low; C[i] = b.close;
        if (st && st.on && upLine) {
          if (added) { for (const k of Object.keys(sst)) sst[k].push(k === 'trend' ? 1 : null); }
          const before = sst.trend[i];
          TXTREND.stAt(H, L, C, i, st.period, st.mult, st.rma, sst);
          if (added || sst.trend[i] !== before) drawSt(); // 新 K 或盤中翻轉：前一根的斷點與標記要重畫，整段重算
          else {
            const [u, d] = stPoints(i);
            upLine.update(u); dnLine.update(d);
            hl.pts[i] = hlPoint(i); hl.set(hl.pts);
          }
        }
        if (mg && mg.on && mgLine) {
          if (added) mgv.push(null);
          TXTREND.mgAt(C, i, mg.period, mgv);
          if (mgv[i] !== null) mgLine.update({ time: b.time, value: round(mgv[i]) });
        }
      }
    });

    tx.legendExtras.push((time) => {
      const i = index.get(time);
      if (i === undefined) return '';
      let out = '';
      const p = st && st.on ? TXTREND.stLine(sst, i) : null;
      if (p) {
        const color = p.trend === 1 ? st.up_color : st.dn_color;
        out += `<span class="ma-val" style="color:${color}">ST ${p.trend === 1 ? '多' : '空'} <b style="color:${color}">${p.value.toFixed(tx.digits)}</b></span>`;
      }
      if (mg && mg.on && mgv[i] != null) {
        out += `<span class="ma-val" style="color:${mg.color}">MG${mg.period} <b style="color:${mg.color}">${mgv[i].toFixed(tx.digits)}</b></span>`;
      }
      return out;
    });

    // ---- 設定面板 -------------------------------------------------------------
    const box = document.getElementById('panel-trend');
    const el = (tag, props = {}, ...kids) => { const e = Object.assign(document.createElement(tag), props); e.append(...kids); return e; };

    async function save(key, patch) {
      const s = await tx.saveSettings({ [key]: patch });
      if (!s || !s[key]) return;
      st = s.supertrend || st; mg = s.mcginley || mg;
      render();
      redraw();
    }
    function numField(key, cfg, name, label, lo, hi, step, help) {
      const id = `${key}-${name}`;
      const input = el('input', { type: 'number', id, min: lo, max: hi, step, value: cfg[name] });
      input.addEventListener('change', () => {
        if (input.checkValidity() && input.value !== '') save(key, { [name]: Number(input.value) });
      });
      return el('div', { className: 'field' }, el('label', { htmlFor: id, textContent: label }), input,
        el('span', { className: 'range', textContent: `${lo}～${hi}` }), help ? el('div', { className: 'help', textContent: help }) : '');
    }
    function boolField(key, cfg, name, label, help) {
      const id = `${key}-${name}`;
      const cb = el('input', { type: 'checkbox', id, checked: cfg[name] });
      cb.addEventListener('change', () => save(key, { [name]: cb.checked }));
      return el('div', { className: 'field bool' }, cb, el('label', { htmlFor: id, textContent: label }),
        help ? el('div', { className: 'help', textContent: help }) : '');
    }
    function colorPick(key, cfg, name, label, preview) {
      const color = el('input', { type: 'color', value: cfg[name], title: `${label} 顏色` });
      color.addEventListener('input', () => preview(color.value)); // 選色時先預覽，選定才存
      color.addEventListener('change', () => save(key, { [name]: color.value }));
      return el('label', { className: 'dmi-color' }, color, label);
    }
    function widthSelect(key, cfg, title) {
      const width = el('select', { title });
      for (let w = 1; w <= 4; w++) width.append(el('option', { value: w, textContent: `${w}px`, selected: w === cfg.width }));
      width.addEventListener('change', () => save(key, { width: Number(width.value) }));
      return width;
    }
    function head(key, cfg, title) {
      const on = el('input', { type: 'checkbox', checked: cfg.on, id: `${key}-on` });
      on.addEventListener('change', () => save(key, { on: on.checked }));
      return el('div', { className: 'mod-head' }, el('label', { htmlFor: `${key}-on`, className: 'ind-on' }, on, title),
        el('span', { className: 'rsi-style' }, widthSelect(key, cfg, `${title} 線條粗細`)));
    }

    function render() {
      if (!st || !mg) return;
      box.innerHTML = '';
      const a = el('section', { className: 'mod' + (st.on ? '' : ' off') });
      a.append(
        head('supertrend', st, 'Supertrend'),
        el('div', { className: 'dmi-colors' },
          colorPick('supertrend', st, 'up_color', '多頭線', (v) => upLine && upLine.applyOptions({ color: v })),
          colorPick('supertrend', st, 'dn_color', '空頭線', (v) => dnLine && dnLine.applyOptions({ color: v }))),
        numField('supertrend', st, 'period', 'ATR 週期', 1, 100, 1),
        numField('supertrend', st, 'mult', 'ATR 倍數', 0.5, 10, 0.1,
          '線＝K 棒中價 ± 倍數 × ATR；收盤跌破多頭線轉空（Sell）、站上空頭線轉多（Buy）。倍數越大越不容易翻轉'),
        boolField('supertrend', st, 'rma', 'ATR 用 Wilder 平滑', '關閉＝改用真實波幅的簡單平均（TradingView「Change ATR Calculation Method」）'),
        boolField('supertrend', st, 'signals', '顯示 Buy／Sell 標記', '關閉時轉向處只標小圓點'),
        boolField('supertrend', st, 'highlight', '趨勢底色', 'K 棒中心價與趨勢線之間塗上多空顏色'),
      );
      const b = el('section', { className: 'mod' + (mg.on ? '' : ' off') });
      b.append(
        head('mcginley', mg, 'McGinley Dynamic'),
        el('div', { className: 'dmi-colors' },
          colorPick('mcginley', mg, 'color', '線色', (v) => mgLine && mgLine.applyOptions({ color: v }))),
        numField('mcginley', mg, 'period', '週期', 1, 200, 1,
          '會自己調速度的均線：價格離線越遠追得越快，比一般均線少延遲。價格在線上偏多、線下偏空'),
      );
      box.append(a, b);
    }

    tx.onTheme.push(() => hl.set(hl.pts));

    tx.ready.then((s) => {
      if (!s || !s.supertrend || !s.mcginley) return;
      st = s.supertrend; mg = s.mcginley;
      render();
      redraw();
    });
  })();
}
