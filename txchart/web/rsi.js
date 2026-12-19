/* RSI 副圖（Wilder，預設 14 期）：超買超賣線、50 中線、背離標記；週期、門檻、顏色可在「分析設定」調整。
   計算與背離偵測放在 TXRSI（純函式，可在 node 測試），畫圖部分只在瀏覽器執行。 */
const TXRSI = (() => {
  const value = (g, l) => (l === 0 ? (g === 0 ? 50 : 100) : 100 - 100 / (1 + g / l));

  // 第 i 根的 Wilder 平滑（需要 i-1 的平均漲跌）
  function step(closes, i, n, s) {
    const d = closes[i] - closes[i - 1];
    s.ag[i] = (s.ag[i - 1] * (n - 1) + Math.max(d, 0)) / n;
    s.al[i] = (s.al[i - 1] * (n - 1) + Math.max(-d, 0)) / n;
    s.rsi[i] = value(s.ag[i], s.al[i]);
  }

  // 回傳 {rsi, ag, al}：前 n 根資料不足，rsi 為 null；第 n 根用前 n 個漲跌的簡單平均起算
  function compute(closes, n) {
    const len = closes.length;
    const s = { rsi: new Array(len).fill(null), ag: new Array(len).fill(null), al: new Array(len).fill(null) };
    if (len <= n) return s;
    let g = 0, l = 0;
    for (let i = 1; i <= n; i++) {
      const d = closes[i] - closes[i - 1];
      if (d > 0) g += d; else l -= d;
    }
    s.ag[n] = g / n; s.al[n] = l / n; s.rsi[n] = value(s.ag[n], s.al[n]);
    for (let i = n + 1; i < len; i++) step(closes, i, n, s);
    return s;
  }

  // 轉折點：左右各 k 根都沒有更極端的值（左邊相等不算，避免平頂重複）；只看 end 之前、右邊已有 k 根的位置
  function pivots(vals, k, end, high) {
    const out = [];
    for (let i = k; i < end - k; i++) {
      const v = vals[i];
      let ok = true;
      for (let j = i - k; j <= i + k && ok; j++) {
        if (j === i) continue;
        const beyond = high ? vals[j] > v : vals[j] < v;
        if (beyond || (j < i && vals[j] === v)) ok = false;
      }
      if (ok) out.push(i);
    }
    return out;
  }

  // 一般背離：相鄰兩個價格轉折，間隔 5～60 根
  //   底背離：價格低點更低、RSI 低點更高，且前一個 RSI 低點在 50 以下
  //   頂背離：價格高點更高、RSI 高點更低，且前一個 RSI 高點在 50 以上
  function divergences(highs, lows, rsi, k, end) {
    const out = [];
    const scan = (idx, price, bull) => {
      for (let a = 0; a + 1 < idx.length; a++) {
        const p1 = idx[a], p2 = idx[a + 1], gap = p2 - p1;
        if (gap < 5 || gap > 60 || rsi[p1] == null || rsi[p2] == null) continue;
        if (bull && price[p2] < price[p1] && rsi[p2] > rsi[p1] && rsi[p1] < 50) out.push({ bull, p1, p2 });
        if (!bull && price[p2] > price[p1] && rsi[p2] < rsi[p1] && rsi[p1] > 50) out.push({ bull, p1, p2 });
      }
    };
    scan(pivots(lows, k, end, false), lows, true);
    scan(pivots(highs, k, end, true), highs, false);
    return out.sort((x, y) => x.p2 - y.p2);
  }

  return { compute, step, pivots, divergences, value };
})();

if (typeof module !== 'undefined' && module.exports) {
  module.exports = TXRSI;
} else {
  (() => {
    const tx = window.txchart;
    const { chart, LWC } = tx;
    // 副圖放在最下方新開的窗格（0 = K 線、1 = 成交量）；其他副圖關掉時窗格會往上移，所以每次都向 line 問目前位置
    const pane = () => line.getPane().paneIndex();
    const MAX_DIVS = 6; // 只畫最近幾個背離
    const RANGE = () => ({ priceRange: { minValue: 0, maxValue: 100 } });

    let cfg = null;
    let arr = [], closes = [];
    const index = new Map();
    let st = { rsi: [], ag: [], al: [] };
    let line = null, markers = null, guides = [], divLines = [];

    function ensure() {
      if (line) return;
      line = chart.addSeries(LWC.LineSeries, {
        priceLineVisible: false, lastValueVisible: true, crosshairMarkerVisible: true,
        priceFormat: { type: 'price', precision: 1, minMove: 0.1 }, autoscaleInfoProvider: RANGE,
      }, chart.panes().length);
      line.getPane().setStretchFactor(0.4);
      markers = LWC.createSeriesMarkers(line, []);
    }
    function teardown() {
      if (!line) return;
      divLines.forEach((s) => chart.removeSeries(s));
      divLines = [];
      chart.removeSeries(line);
      line = null; markers = null; guides = []; // 窗格沒有序列後圖表會自動移除
    }

    function drawGuides() {
      guides.forEach((g) => line.removePriceLine(g));
      const color = tx.color('--muted');
      guides = [cfg.upper, 50, cfg.lower].map((price) => line.createPriceLine({
        price, color, lineWidth: 1, lineStyle: price === 50 ? LWC.LineStyle.Dotted : LWC.LineStyle.Dashed,
        axisLabelVisible: price !== 50, title: '',
      }));
    }

    function drawDivs() {
      divLines.forEach((s) => chart.removeSeries(s));
      divLines = [];
      if (!line || !cfg.divergence) { if (markers) markers.setMarkers([]); return; }
      // 最後一根還在變動，不拿來判斷轉折；轉折要等右邊 pivot 根收完才確認，標出後不會再變
      const end = arr.length - 1;
      const found = TXRSI.divergences(arr.map((b) => b.high), arr.map((b) => b.low), st.rsi, cfg.pivot, end).slice(-MAX_DIVS);
      const up = tx.color('--up'), down = tx.color('--down');
      for (const d of found) {
        const s = chart.addSeries(LWC.LineSeries, {
          color: d.bull ? up : down, lineWidth: 2, priceLineVisible: false, lastValueVisible: false,
          crosshairMarkerVisible: false, autoscaleInfoProvider: RANGE,
        }, pane());
        s.setData([{ time: arr[d.p1].time, value: st.rsi[d.p1] }, { time: arr[d.p2].time, value: st.rsi[d.p2] }]);
        divLines.push(s);
      }
      markers.setMarkers(found.map((d) => ({
        time: arr[d.p2].time,
        position: d.bull ? 'belowBar' : 'aboveBar',
        shape: d.bull ? 'arrowUp' : 'arrowDown',
        color: d.bull ? up : down,
        text: d.bull ? '底背離' : '頂背離',
      })));
    }

    function points() {
      const out = [];
      for (let i = 0; i < arr.length; i++) if (st.rsi[i] != null) out.push({ time: arr[i].time, value: st.rsi[i] });
      return out;
    }

    function redraw() {
      if (!cfg) return;
      if (!cfg.on) { teardown(); tx.refreshLegend(); return; }
      ensure();
      line.applyOptions({ color: cfg.color, lineWidth: cfg.width });
      st = TXRSI.compute(closes, cfg.period);
      line.setData(points());
      drawGuides();
      drawDivs();
      tx.refreshLegend();
    }

    tx.onReload.push((tf, bars) => {
      arr = bars.slice();
      closes = arr.map((b) => b.close);
      index.clear();
      arr.forEach((b, i) => index.set(b.time, i));
      redraw();
    });
    tx.onBars.push((tf, list) => {
      if (!cfg || !cfg.on || !line) return;
      let newBar = false;
      for (const b of list) {
        const last = arr[arr.length - 1];
        let i;
        if (last && b.time === last.time) { i = arr.length - 1; arr[i] = b; closes[i] = b.close; }
        else if (!last || b.time > last.time) {
          i = arr.push(b) - 1; closes.push(b.close); index.set(b.time, i);
          st.rsi.push(null); st.ag.push(null); st.al.push(null);
          newBar = true;
        } else continue; // 舊 K 被修正：主程式會整批重載
        if (i <= cfg.period) { st = TXRSI.compute(closes, cfg.period); line.setData(points()); }
        else { TXRSI.step(closes, i, cfg.period, st); line.update({ time: b.time, value: st.rsi[i] }); }
      }
      if (newBar) drawDivs(); // 前一根剛收完，才可能確認新的轉折
    });
    tx.onTheme.push(() => { if (line) { drawGuides(); drawDivs(); } });

    tx.legendExtras.push((time) => {
      if (!cfg || !cfg.on) return '';
      const i = index.get(time);
      const v = i === undefined ? null : st.rsi[i];
      return v == null ? '' : `<span class="ma-val" style="color:${cfg.color}">RSI${cfg.period} <b style="color:${cfg.color}">${v.toFixed(1)}</b></span>`;
    });

    // ---- 設定面板 -------------------------------------------------------------
    const box = document.getElementById('panel-rsi');
    const el = (tag, props = {}, ...kids) => { const e = Object.assign(document.createElement(tag), props); e.append(...kids); return e; };

    async function save(patch) {
      const s = await tx.saveSettings({ rsi: patch });
      if (!s) return;
      cfg = s.rsi;
      render();
      redraw();
    }
    function numField(key, label, lo, hi, help) {
      const id = `rsi-${key}`;
      const input = el('input', { type: 'number', id, min: lo, max: hi, step: 1, value: cfg[key] });
      input.addEventListener('change', () => { if (input.checkValidity() && input.value !== '') save({ [key]: Number(input.value) }); });
      return el('div', { className: 'field' }, el('label', { htmlFor: id, textContent: label }), input,
        el('span', { className: 'range', textContent: `${lo}～${hi}` }), help ? el('div', { className: 'help', textContent: help }) : '');
    }
    function render() {
      if (!cfg) return;
      box.innerHTML = '';
      const on = el('input', { type: 'checkbox', checked: cfg.on, id: 'rsi-on' });
      on.addEventListener('change', () => save({ on: on.checked }));
      const color = el('input', { type: 'color', value: cfg.color, title: 'RSI 顏色' });
      color.addEventListener('input', () => { if (line) line.applyOptions({ color: color.value }); });
      color.addEventListener('change', () => save({ color: color.value }));
      const width = el('select', { title: 'RSI 粗細' });
      for (let w = 1; w <= 4; w++) width.append(el('option', { value: w, textContent: `${w}px`, selected: w === cfg.width }));
      width.addEventListener('change', () => save({ width: Number(width.value) }));
      const div = el('input', { type: 'checkbox', checked: cfg.divergence, id: 'rsi-div' });
      div.addEventListener('change', () => save({ divergence: div.checked }));

      const sec = el('section', { className: 'mod' + (cfg.on ? '' : ' off') });
      sec.append(
        el('div', { className: 'mod-head' }, el('label', { htmlFor: 'rsi-on' }, on, 'RSI 副圖'), el('span', { className: 'rsi-style' }, color, width)),
        numField('period', '週期', 2, 50, 'Wilder 平滑；台灣看盤軟體常用 6、12，5 分 K 當沖可試 9'),
        numField('upper', '超買線', 51, 95),
        numField('lower', '超賣線', 5, 49),
        el('div', { className: 'field bool' }, div, el('label', { htmlFor: 'rsi-div', textContent: '標示背離' }),
          el('div', { className: 'help', textContent: '價格創新低但 RSI 沒有 → 底背離；價格創新高但 RSI 沒有 → 頂背離。轉折右邊的 K 收完才確認，標出後不會再變' })),
        numField('pivot', '背離轉折判定（左右各幾根）', 2, 10),
      );
      box.append(sec);
    }

    tx.ready.then((s) => {
      if (!s || !s.rsi) return;
      cfg = s.rsi;
      render();
      redraw();
    });
  })();
}
