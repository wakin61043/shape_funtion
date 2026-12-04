/* 分析圖層：向 /api/overlays 取圖形，用 Lightweight Charts 的 series primitive 畫在 K 線上。 */
(() => {
  const tx = window.txchart;
  const { chart, candles, LWC } = tx;

  const STYLE = {
    'ob-bull': { stroke: 'rgba(229,72,77,0.75)', fill: 'rgba(229,72,77,0.14)', text: '#ff8a8e' },
    'ob-bear': { stroke: 'rgba(47,163,107,0.75)', fill: 'rgba(47,163,107,0.14)', text: '#5fd39a' },
    'sr-res': { stroke: 'rgba(255,166,61,0.55)', fill: 'rgba(255,166,61,0.07)', text: '#ffb35c' },
    'sr-sup': { stroke: 'rgba(76,141,255,0.55)', fill: 'rgba(76,141,255,0.07)', text: '#7aa9ff' },
    'fib': { stroke: 'rgba(154,164,178,0.55)', text: '#9aa4b2' },
    'fib-key': { stroke: 'rgba(230,195,74,0.9)', text: '#e6c34a' },
    'fib-leg': { stroke: 'rgba(154,164,178,0.45)', text: '#9aa4b2' },
    'pat-bull': { stroke: '#ff7a7f', text: '#ff7a7f' },
    'pat-bear': { stroke: '#4fd18b', text: '#4fd18b' },
  };
  const st = (k) => STYLE[k] || { stroke: '#888', fill: 'rgba(136,136,136,0.1)', text: '#aaa' };

  // ---- 繪圖 primitive -------------------------------------------------------
  class OverlayPrimitive {
    constructor() {
      this.shapes = [];
      this._request = null;
      this._back = { zOrder: () => 'bottom', renderer: () => ({ draw: (t) => this._draw(t, true) }) };
      this._front = { zOrder: () => 'normal', renderer: () => ({ draw: (t) => this._draw(t, false) }) };
    }
    attached(p) { this._request = p.requestUpdate; }
    detached() { this._request = null; }
    updateAllViews() {}
    paneViews() { return [this._back, this._front]; }
    set(shapes) { this.shapes = shapes; this._request && this._request(); }

    _draw(target, back) {
      target.useMediaCoordinateSpace(({ context: ctx, mediaSize }) => {
        const ts = chart.timeScale();
        const X = (t, w) => (t == null ? w : ts.timeToCoordinate(t));
        const Y = (p) => candles.priceToCoordinate(p);
        const W = mediaSize.width;
        ctx.save();
        ctx.font = '11px "Microsoft JhengHei", "PingFang TC", sans-serif';
        ctx.textBaseline = 'middle';
        for (const s of this.shapes) {
          const c = st(s.style);
          if (s.kind === 'box') {
            const x1 = X(s.start, W), x2 = X(s.end, W), y1 = Y(s.top), y2 = Y(s.bottom);
            if (x1 == null || x2 == null || y1 == null || y2 == null) continue;
            if (back) {
              ctx.globalAlpha = s.faded ? 0.4 : 1;
              ctx.fillStyle = c.fill;
              ctx.fillRect(x1, y1, x2 - x1, y2 - y1);
              ctx.strokeStyle = c.stroke;
              ctx.lineWidth = 1;
              ctx.setLineDash(s.faded ? [3, 3] : []);
              ctx.strokeRect(x1 + 0.5, y1 + 0.5, x2 - x1, y2 - y1);
              ctx.globalAlpha = 1;
            } else if (s.label) {
              label(ctx, s.label, s.end == null ? x2 - 6 : x1 + 4, (y1 + y2) / 2, c.text, s.end == null);
            }
          } else if (!back && s.kind === 'hline') {
            const x1 = X(s.start, W), x2 = X(s.end, W), y = Y(s.price);
            if (x1 == null || x2 == null || y == null) continue;
            line(ctx, [[x1, y], [x2, y]], c.stroke, s.dashed, s.style === 'fib-key' ? 1.5 : 1);
            if (s.label) label(ctx, s.label, s.end == null ? x2 - 6 : x2 + 4, y - 7, c.text, s.end == null);
          } else if (!back && s.kind === 'polyline') {
            const pts = s.points.map(([t, p]) => [X(t, W), Y(p)]);
            if (pts.some(([x, y]) => x == null || y == null)) continue;
            line(ctx, pts, c.stroke, s.dashed, 1.5);
            if (s.label) label(ctx, s.label, pts[pts.length - 1][0] + 4, pts[pts.length - 1][1], c.text, false);
          }
        }
        ctx.restore();
      });
    }
  }
  function line(ctx, pts, color, dashed, width) {
    ctx.strokeStyle = color;
    ctx.lineWidth = width;
    ctx.setLineDash(dashed ? [5, 4] : []);
    ctx.beginPath();
    pts.forEach(([x, y], i) => (i ? ctx.lineTo(x, y) : ctx.moveTo(x, y)));
    ctx.stroke();
    ctx.setLineDash([]);
  }
  function label(ctx, text, x, y, color, alignRight) {
    const w = ctx.measureText(text).width;
    const left = alignRight ? x - w : x;
    ctx.fillStyle = 'rgba(14,17,22,0.75)';
    ctx.fillRect(left - 3, y - 8, w + 6, 16);
    ctx.fillStyle = color;
    ctx.fillText(text, left, y);
  }

  const prim = new OverlayPrimitive();
  candles.attachPrimitive(prim);
  const markers = LWC.createSeriesMarkers(candles, []);

  // ---- 圖層開關 -------------------------------------------------------------
  const DEFAULT_ON = ['ob', 'sr'];
  let enabled;
  try { enabled = JSON.parse(localStorage.getItem('layers')) || DEFAULT_ON; } catch (_) { enabled = DEFAULT_ON; }

  async function buildToggles() {
    const mods = await (await fetch('/api/modules')).json();
    const box = document.getElementById('layers');
    box.innerHTML = '';
    for (const m of mods) {
      const lab = document.createElement('label');
      lab.className = 'layer';
      const cb = document.createElement('input');
      cb.type = 'checkbox';
      cb.checked = enabled.includes(m.key);
      cb.addEventListener('change', () => {
        enabled = mods.map((x) => x.key).filter((k) => (k === m.key ? cb.checked : enabled.includes(k)));
        try { localStorage.setItem('layers', JSON.stringify(enabled)); } catch (_) {}
        refresh();
      });
      lab.append(cb, document.createTextNode(m.name));
      box.append(lab);
    }
  }

  // ---- 取資料 ---------------------------------------------------------------
  let seq = 0;
  async function refresh() {
    const my = ++seq;
    const tf = tx.tf;
    let data = { overlays: {} };
    if (enabled.length) {
      try {
        data = await (await fetch(`/api/overlays?tf=${tf}&on=${enabled.join(',')}`)).json();
      } catch (_) { return; }
    }
    if (my !== seq || tf !== tx.tf) return; // 已有較新的請求
    const all = Object.values(data.overlays).flat();
    prim.set(all.filter((s) => s.kind !== 'marker'));
    markers.setMarkers(
      all.filter((s) => s.kind === 'marker')
        .sort((a, b) => a.time - b.time)
        .map((m) => ({
          time: m.time,
          position: m.above ? 'aboveBar' : 'belowBar',
          shape: m.above ? 'arrowDown' : 'arrowUp',
          color: st(m.style).text,
          text: m.text,
        })),
    );
  }

  let lastTime = null;
  tx.onReload.push((tf, bars) => {
    lastTime = bars.length ? bars[bars.length - 1].time : null;
    refresh();
  });
  tx.onBars.push((tf, list) => {
    // 只有新 K 棒出現（上一根完成）才重算
    const newest = list.reduce((m, b) => Math.max(m, b.time), lastTime ?? 0);
    if (lastTime !== null && newest > lastTime) refresh();
    lastTime = newest;
  });

  buildToggles();
  refresh();
})();
