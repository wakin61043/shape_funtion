/* K 線圖：蠟燭、成交量、均線、Supertrend、McGinley、部位與委託價格線（可拖曳改價）、成交箭頭、手動繪圖（與看盤程式共用 draw.js）。
   資料來自 TXCORE.Series／Indicators，每一格畫面只更新有變動的 K 棒。 */
const SCHEDULE = { day: [31500, 49500], night: [54000, 18000] }; // 日盤 08:45–13:45、夜盤 15:00–05:00（秒）
class ChartView {
  constructor(app) {
    this.app = app;
    this.LWC = window.LightweightCharts;
    this.el = document.getElementById('chart');
    this.legend = document.getElementById('legend');
    const LWC = this.LWC;
    this.chart = LWC.createChart(this.el, {
      autoSize: true,
      layout: { fontSize: 12, attributionLogo: false, panes: { enableResize: true } },
      timeScale: { timeVisible: true, secondsVisible: false, rightOffset: 6, tickMarkFormatter: (t, type) => app.tickMark(t, type) },
      crosshair: { mode: LWC.CrosshairMode.Normal },
      localization: { locale: 'zh-TW', timeFormatter: (t) => app.time(t, this.tf) },
    });
    this.candles = this.chart.addSeries(LWC.CandlestickSeries, { borderVisible: false, priceFormat: { type: 'price', precision: 0, minMove: 1 } });
    this.volume = this.chart.addSeries(LWC.HistogramSeries, { priceFormat: { type: 'volume' }, priceLineVisible: false, lastValueVisible: false }, 1);
    this.chart.panes()[1].setStretchFactor(0.18);
    this.fillMarks = LWC.createSeriesMarkers(this.candles, []);
    this.mas = new Map(); // 週期 → 線
    this.st = null; // Supertrend 的兩條線與標記
    this.mg = null;
    this.priceLines = [];
    this.lineKey = '';
    this.hover = null;
    this.drawn = 0;
    this.times = []; // 每根 K 的時間（秒），繪圖用
    this._highlight();
    this._drag(); // 要比繪圖先掛上事件：游標模式下停損、委託線優先於圖形
    this._draw();
    this.chart.subscribeCrosshairMove((p) => { this.hover = p && p.time !== undefined ? p.time : null; this.showLegend(); });
    this.chart.timeScale().subscribeVisibleLogicalRangeChange((r) => { if (r && r.from < 150) this._older(); });
  }
  color(name) { return getComputedStyle(document.documentElement).getPropertyValue(name).trim(); }

  // ---- 換模擬、換週期、換指標設定 ----
  open(tf) {
    const { engine: e, prefs } = this.app;
    this.tf = tf;
    this.bars = { 1: 5000, 5: 4000, 10: 3500, 60: 2500 }[tf] || 5000;
    this.series = new TXCORE.Series(e.mkt, tf, prefs.night);
    this.series.rebuild(e.i, e.k, this.bars);
    this.ind = new TXCORE.Indicators(this.series, prefs);
    this.chart.applyOptions({ timeScale: { timeVisible: tf !== 'D' } });
    this.drawAll();
    const n = this.series.length, width = this.el.clientWidth < 600 ? 70 : 150;
    this.chart.timeScale().setVisibleLogicalRange({ from: n - width, to: n + 8 });
    this.candles.priceScale().applyOptions({ autoScale: true });
    this.draw.onReload.forEach((fn) => fn());
  }
  theme() {
    const c = (n) => this.color(n);
    this.chart.applyOptions({
      layout: { background: { color: c('--bg') }, textColor: c('--muted'), panes: { separatorColor: c('--line'), separatorHoverColor: c('--edge') } },
      grid: { vertLines: { color: c('--grid') }, horzLines: { color: c('--grid') } },
      rightPriceScale: { borderColor: c('--line') }, timeScale: { borderColor: c('--line') },
      crosshair: { vertLine: { labelBackgroundColor: c('--muted') }, horzLine: { labelBackgroundColor: c('--muted') } },
    });
    this.up = c('--up'); this.down = c('--down');
    this.candles.applyOptions({ upColor: this.up, downColor: this.down, wickUpColor: this.up, wickDownColor: this.down });
    if (this.series) this.drawAll();
    this.draw.onTheme.forEach((fn) => fn());
  }
  restyle() { this.ind.configure(this.app.prefs); this.drawAll(); }
  _older() { // 往左拖到底：多載入一倍的 K 棒
    if (this.loading || !this.series || !this.series.hasOlder || this.series.length > 60000) return;
    this.loading = true;
    setTimeout(() => {
      const { engine: e } = this.app;
      this.bars = Math.max(this.bars * 2, this.series.length * 2);
      this.series.rebuild(e.i, e.k, this.bars);
      this.ind.configure(this.app.prefs);
      this.drawAll();
      this.loading = false;
    }, 0);
  }

  // 把 t0～t1（秒）那段移到畫面中間，還沒載入就先往前載；太久以前、K 棒太多時回傳 false
  reveal(t0, t1) {
    const { engine: e, prefs } = this.app, { mkt } = e, s = this.series, minute = Math.floor(t0 / 60);
    if (this.tf !== 'D' && s.length && minute < s.t[Math.min(200, s.length - 1)] && s.hasOlder) {
      const bars = Math.ceil((e.i - mkt.find(minute)) / this.tf) + 600; // 多留一段給均線
      if (bars > 200000) return false;
      this.bars = Math.max(this.bars, bars);
      s.rebuild(e.i, e.k, this.bars);
      this.ind.configure(prefs);
      this.drawAll();
    }
    const at = (sec) => { let lo = 0, hi = s.length - 1; while (lo < hi) { const mid = (lo + hi + 1) >> 1; if (s.t[mid] * 60 <= sec) lo = mid; else hi = mid - 1; } return lo; };
    const a = at(t0), b = Math.max(a, at(t1)), width = Math.max(this.el.clientWidth < 600 ? 60 : 130, (b - a) * 1.5), mid = (a + b) / 2;
    this.chart.timeScale().setVisibleLogicalRange({ from: mid - width / 2, to: mid + width / 2 });
    this.candles.priceScale().applyOptions({ autoScale: true });
    return true;
  }

  // ---- 畫圖 ----
  bar(i) { const s = this.series; return { time: s.t[i] * 60, open: s.o[i], high: s.h[i], low: s.l[i], close: s.c[i] }; }
  vol(i) { const s = this.series; return { time: s.t[i] * 60, value: s.v[i], color: (s.c[i] >= s.o[i] ? this.up : this.down) + '99' }; }
  _list(fn) { const out = []; for (let i = 0; i < this.series.length; i++) { const p = fn(i); if (p) out.push(p); } return out; }
  _line(options) {
    return this.chart.addSeries(this.LWC.LineSeries, { priceLineVisible: false, lastValueVisible: false, crosshairMarkerVisible: false, priceFormat: { type: 'price', precision: 1, minMove: 0.1 }, ...options });
  }
  drawAll() {
    const ts = this.chart.timeScale(), range = this.drawn ? ts.getVisibleLogicalRange() : null, before = this.drawn;
    this.times = this.series.t.map((t) => t * 60);
    this.candles.setData(this._list((i) => this.bar(i)));
    this.volume.setData(this._list((i) => this.vol(i)));
    for (const m of this.app.prefs.ma) {
      let line = this.mas.get(m.period);
      if (!m.on) { if (line) { this.chart.removeSeries(line); this.mas.delete(m.period); } continue; }
      if (!line) { line = this._line({}); this.mas.set(m.period, line); }
      line.applyOptions({ color: m.color, lineWidth: m.width });
      line.setData(this._list((i) => this._ma(i, m.period)));
    }
    const mg = this.app.prefs.mcginley;
    if (!mg.on && this.mg) { this.chart.removeSeries(this.mg); this.mg = null; }
    if (mg.on) {
      if (!this.mg) this.mg = this._line({});
      this.mg.applyOptions({ color: mg.color, lineWidth: mg.width });
      this.mg.setData(this._list((i) => this._mg(i)));
    }
    this._drawTrend();
    this.drawn = this.series.length;
    if (range) { // 以最新一根為準保持原本的位置
      const gap = range.to - before, width = range.to - range.from;
      ts.setVisibleLogicalRange({ from: this.drawn + gap - width, to: this.drawn + gap });
    }
    this.marks();
    this.lines(true);
    this.showLegend();
  }
  _ma(i, period) { const v = this.ind.ma(i, period); return v === null ? null : { time: this.series.t[i] * 60, value: Math.round(v * 10) / 10 }; }
  _mg(i) { const v = this.ind.mg[i]; return v === null ? null : { time: this.series.t[i] * 60, value: Math.round(v * 10) / 10 }; }

  // 引擎前進之後呼叫
  tick() {
    const { engine: e, prefs } = this.app, before = this.drawn;
    if (this.series.length > 40000 && this.tf !== 'D' && this.series.length > this.bars * 3) { this.series.rebuild(e.i, e.k, this.bars); this.ind.configure(prefs); this.drawAll(); return; }
    this.ind.update(this.series.advance(e.i, e.k));
    const n = this.series.length;
    if (n - before > 200) { this.drawAll(); return; }
    for (let i = Math.max(0, before - 1); i < n; i++) {
      this.times[i] = this.series.t[i] * 60;
      this.candles.update(this.bar(i));
      this.volume.update(this.vol(i));
      for (const [period, line] of this.mas) { const p = this._ma(i, period); if (p) line.update(p); }
      if (this.mg) { const p = this._mg(i); if (p) this.mg.update(p); }
    }
    this._tickTrend(before);
    this.drawn = n;
    this.lines();
    this.showLegend();
  }

  // ---- Supertrend ----
  // 圖表元件會把空白點兩側連起來，所以一段趨勢的最後一點設成透明（線段顏色取起點），線就在轉向處斷開
  _trendPoints(i) {
    const time = this.series.t[i] * 60, p = this.ind.trend(i);
    if (!p) return [{ time }, { time }];
    const pt = { time, value: Math.round(p.value * 10) / 10 }, next = this.ind.st.trend[i + 1];
    if (next !== undefined && next !== p.trend) pt.color = 'transparent';
    return p.trend === 1 ? [pt, { time }] : [{ time }, pt];
  }
  _flip(i) { const p = this.ind.trend(i); return p ? p.signal : 0; }
  _drawTrend() {
    const cfg = this.app.prefs.supertrend, { LWC, chart } = this;
    if (!cfg.on) {
      if (this.st) { chart.removeSeries(this.st.up); chart.removeSeries(this.st.dn); this.st = null; }
      this._repaint();
      return;
    }
    if (!this.st) {
      const up = this._line({}), dn = this._line({});
      this.st = { up, dn, buy: LWC.createSeriesMarkers(up, []), sell: LWC.createSeriesMarkers(dn, []) };
    }
    const { up, dn, buy, sell } = this.st, ups = [], dns = [], b = [], s = [];
    up.applyOptions({ color: cfg.up_color, lineWidth: cfg.width });
    dn.applyOptions({ color: cfg.dn_color, lineWidth: cfg.width });
    for (let i = 0; i < this.series.length; i++) {
      const [u, d] = this._trendPoints(i), flip = this._flip(i);
      ups.push(u); dns.push(d);
      if (!flip) continue;
      const long = flip === 1;
      (long ? b : s).push({
        time: this.series.t[i] * 60, price: this.ind.trend(i).value, position: long ? 'atPriceBottom' : 'atPriceTop',
        shape: cfg.signals ? (long ? 'arrowUp' : 'arrowDown') : 'circle', color: long ? cfg.up_color : cfg.dn_color,
        text: cfg.signals ? (long ? 'Buy' : 'Sell') : '', size: cfg.signals ? 1 : 0.5,
      });
    }
    up.setData(ups); dn.setData(dns); buy.setMarkers(b); sell.setMarkers(s);
    this.lastFlip = this._flip(this.series.length - 1);
    this._repaint();
  }
  _tickTrend(before) {
    if (!this.st) return;
    const n = this.series.length;
    let redraw = this._flip(before - 1) !== this.lastFlip;
    for (let i = before; i < n && !redraw; i++) redraw = this._flip(i) !== 0;
    if (redraw) { this._drawTrend(); return; } // 轉向：前一根的斷點與標記都要改，整段重畫
    for (let i = Math.max(0, before - 1); i < n; i++) {
      const [u, d] = this._trendPoints(i);
      this.st.up.update(u); this.st.dn.update(d);
    }
    this.lastFlip = this._flip(n - 1);
    this._repaint();
  }
  _repaint() { if (this.repaint) this.repaint(); }
  _highlight() { // 趨勢底色：K 棒中心價（ohlc4）與趨勢線之間塗色，跟 TradingView 的 Highlighter 一樣
    const view = this;
    const alpha = (hex) => { const n = parseInt(hex.slice(1), 16); return `rgba(${(n >> 16) & 255}, ${(n >> 8) & 255}, ${n & 255}, 0.12)`; };
    const renderer = {
      draw(target) {
        const cfg = view.app.prefs.supertrend;
        if (!view.series || !cfg.on || !cfg.highlight) return;
        const ts = view.chart.timeScale(), range = ts.getVisibleLogicalRange(), s = view.series;
        if (!range) return;
        const y = (v) => view.candles.priceToCoordinate(v);
        const point = (i) => {
          const p = i >= 0 && i < s.length ? view.ind.trend(i) : null;
          return p && { trend: p.trend, x: ts.logicalToCoordinate(i), mid: y((s.o[i] + s.h[i] + s.l[i] + s.c[i]) / 4), line: y(p.value) };
        };
        target.useMediaCoordinateSpace(({ context: ctx }) => {
          let a = null;
          for (let i = Math.max(0, Math.floor(range.from) - 1); i <= Math.min(s.length - 1, Math.ceil(range.to) + 1); i++) {
            const b = point(i);
            if (a && b && a.trend === b.trend && ![a.x, a.mid, a.line, b.x, b.mid, b.line].includes(null)) {
              ctx.fillStyle = alpha(b.trend === 1 ? cfg.up_color : cfg.dn_color);
              ctx.beginPath();
              ctx.moveTo(a.x, a.mid); ctx.lineTo(b.x, b.mid); ctx.lineTo(b.x, b.line); ctx.lineTo(a.x, a.line);
              ctx.fill();
            }
            a = b;
          }
        });
      },
    };
    this.candles.attachPrimitive({
      attached: (p) => { this.repaint = p.requestUpdate; },
      detached: () => { this.repaint = null; },
      paneViews: () => [{ renderer: () => renderer, zOrder: () => 'bottom' }],
    });
  }

  // ---- 部位、委託、成交 ----
  _levels() {
    const b = this.app.engine.broker, out = [], names = TXCORE.PRODUCTS;
    for (const p of Object.values(b.s.positions)) {
      out.push({ price: p.avg, title: `${names[p.product].name}${p.side > 0 ? '多' : '空'} ${p.qty}`, color: this.color('--accent'), solid: true });
      const set = (key, title) => p[key] !== null && out.push({ price: p[key], title, color: key === 'tp' ? this.up : this.down, move: (price) => b.protect(p.product, { [key]: price }) });
      set('tp', '停利'); set('sl', '停損');
      if (p.trail) out.push({ price: p.best - p.side * p.trail, title: '移動停損', color: '#ffb300' });
    }
    for (const o of b.working) {
      out.push({ price: o.price, title: `${o.side > 0 ? '買' : '賣'}${names[o.product].name} ${o.qty} ${TXCORE.TYPES[o.type]}`, color: this.color('--muted'), move: (price) => b.amend(o.id, { price }) });
    }
    return out;
  }
  lines(force = false) {
    if (this.dragging) return;
    this.levels = this._levels();
    const key = JSON.stringify(this.levels);
    if (key === this.lineKey && !force) return;
    this.lineKey = key;
    this.priceLines.forEach((l) => this.candles.removePriceLine(l));
    const { LineStyle } = this.LWC;
    this.priceLines = this.levels.map((l) => this.candles.createPriceLine({ price: l.price, title: l.title, color: l.color, lineWidth: 1, lineStyle: l.solid ? LineStyle.Solid : LineStyle.Dashed, axisLabelVisible: true }));
  }
  marks() {
    if (this.app.review) this.app.review.place();
    const { mkt, broker } = this.app.engine, s = this.series, out = [];
    for (const f of broker.s.fills) {
      const i = mkt.find(Math.floor(f.time / 60)), at = i < mkt.n && mkt.t[i] * 60 <= f.time ? i : i - 1; // 成交所在的那一分鐘
      const key = at >= 0 ? s.key(at) : null;
      if (key === null || !s.length || key < s.t[0]) continue;
      out.push({ time: key * 60, position: f.side > 0 ? 'belowBar' : 'aboveBar', shape: f.side > 0 ? 'arrowUp' : 'arrowDown', color: f.side > 0 ? this.up : this.down, text: `${f.side > 0 ? '買' : '賣'}${f.qty}` });
    }
    this.fillMarks.setMarkers(out.sort((a, b) => a.time - b.time));
  }
  // 拖曳停利、停損、委託的價格線改價；點圖把價格帶進下單匣
  _drag() {
    const near = (ev) => {
      const y = ev.clientY - this.el.getBoundingClientRect().top, reach = ev.pointerType === 'mouse' ? 6 : 16; // 手指沒那麼準
      let best = null;
      (this.levels || []).forEach((l, k) => {
        const at = l.move ? this.candles.priceToCoordinate(l.price) : null;
        if (at !== null && Math.abs(at - y) <= reach && (!best || Math.abs(at - y) < best.d)) best = { k, d: Math.abs(at - y), offset: at - y };
      });
      return best;
    };
    const priceAt = (ev, offset) => Math.round(this.candles.coordinateToPrice(ev.clientY + offset - this.el.getBoundingClientRect().top));
    // 觸控拖線時圖表不能收到這次觸控：它會當成長按而進入十字線模式，之後就滑不動圖表。
    // touchstart 在 pointerdown 之後、touchend 在 pointerup 之後，所以另外記到 touchend 為止
    let touching = false;
    for (const name of ['touchstart', 'touchmove', 'touchend', 'touchcancel']) {
      this.el.addEventListener(name, (ev) => {
        if (name === 'touchstart' && ev.touches.length === 1) touching = !!this.dragging;
        if (touching) { ev.stopPropagation(); if (ev.cancelable) ev.preventDefault(); }
      }, { capture: true, passive: false });
    }
    this.el.addEventListener('pointerdown', (ev) => {
      if (this.dragging) { ev.stopImmediatePropagation(); return; } // 拖曳中又碰到第二根手指
      const hit = this.draw.drawing.tool === 'cursor' ? near(ev) : null;
      if (!hit) return;
      ev.stopImmediatePropagation(); ev.preventDefault();
      this.dragging = { level: this.levels[hit.k], line: this.priceLines[hit.k], price: null };
      this.chart.applyOptions({ handleScroll: false, handleScale: false });
      const move = (e2) => {
        if (e2.pointerId !== ev.pointerId) return;
        // 上下移動夠多才算改價：在線附近左右滑動圖表、或只是點一下，不會動到停損
        if (this.dragging.price === null && Math.abs(e2.clientY - ev.clientY) < (ev.pointerType === 'mouse' ? 2 : 8)) return;
        this.dragging.price = priceAt(e2, hit.offset); this.dragging.line.applyOptions({ price: this.dragging.price });
      };
      const up = (e2) => {
        if (e2.pointerId !== ev.pointerId) return;
        window.removeEventListener('pointermove', move);
        window.removeEventListener('pointerup', up);
        window.removeEventListener('pointercancel', up);
        const { level, price } = this.dragging;
        this.dragging = null;
        this.chart.applyOptions({ handleScroll: true, handleScale: true });
        if (price !== null && price !== level.price) this.app.act(() => level.move(price));
        this.lines(true);
      };
      window.addEventListener('pointermove', move);
      window.addEventListener('pointerup', up);
      window.addEventListener('pointercancel', up);
    }, true);
    this.el.addEventListener('pointermove', (ev) => { if (!this.dragging) this.el.classList.toggle('grab', !!near(ev)); });
    this.chart.subscribeClick((p) => {
      if (!p.point || (p.paneIndex !== undefined && p.paneIndex !== 0)) return;
      const price = this.candles.coordinateToPrice(p.point.y);
      if (price) this.app.pickPrice(Math.round(price));
    });
  }

  // ---- 手動繪圖 ----
  // 圖形存在每場模擬裡（meta.drawings）：換一場不會看到別場畫的，也就不會透露之後的走勢
  _draw() {
    const view = this, { app } = this;
    this.draw = {
      chart: this.chart, candles: this.candles, digits: 0, drawExtra: true, info: { decimals: 0, schedule: SCHEDULE }, ready: Promise.resolve(null),
      layout: app.prefs.draw, saveLayout: () => app.savePrefs(), color: (name) => view.color(name),
      onTheme: [], onReload: [], onInfo: [], onSymbol: [],
      get chartTf() { return view.tf; },
      get chartTimes() { return view.times; },
      barAt(t) { const i = view.times.lastIndexOf(t); return i < 0 ? null : view.bar(i); },
      barPos: (times) => view.series.locate(times.map((t) => t / 60)).map((p) => p && [p[0], p[1] * 60]),
      loadDrawings: () => app.meta.drawings, saveDrawings(list) { app.meta.drawings = list; app.dirty = true; },
      pointValue: (points) => `${TXCORE.PRODUCTS[app.desk.product].name}每口 ${app.money(points * TXCORE.PRODUCTS[app.desk.product].point)} 元`,
    };
    initDrawing(this.draw);
  }
  loadDrawings(dayOnly) { // 換一場模擬
    this.draw.onInfo.forEach((fn) => fn({ schedule: dayOnly ? { day: SCHEDULE.day } : SCHEDULE }));
    this.draw.onSymbol.forEach((fn) => fn(this.app.meta.id));
  }

  showLegend() {
    const s = this.series;
    if (!s || !s.length) return;
    let i = s.length - 1;
    if (this.hover !== null) {
      let lo = 0, hi = s.length - 1;
      const t = this.hover / 60;
      while (lo < hi) { const mid = (lo + hi + 1) >> 1; if (s.t[mid] <= t) lo = mid; else hi = mid - 1; }
      if (s.t[lo] === t) i = lo;
    }
    const { ma, supertrend: st, mcginley: mg } = this.app.prefs, n = (v) => v.toFixed(1), cls = s.c[i] >= s.o[i] ? 'up' : 'down';
    const item = (color, name, v) => `<i style="--c:${color}">${name} <b>${v}</b></i>`;
    let html = `<b>${this.app.time(s.t[i] * 60, this.tf)}</b>開 <b>${s.o[i]}</b>高 <b>${s.h[i]}</b>低 <b>${s.l[i]}</b>收 <b class="${cls}">${s.c[i]}</b>量 <b>${s.v[i].toLocaleString('en-US')}</b><br>`;
    for (const m of ma) { const v = m.on ? this.ind.ma(i, m.period) : null; if (v !== null) html += item(m.color, `MA${m.period}`, n(v)); }
    const t = st.on ? this.ind.trend(i) : null;
    if (t) html += item(t.trend === 1 ? st.up_color : st.dn_color, `Supertrend ${t.trend === 1 ? '多' : '空'}`, n(t.value));
    if (mg.on && this.ind.mg[i]) html += item(mg.color, 'McGinley', n(this.ind.mg[i]));
    this.legend.innerHTML = html;
  }
}
