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
              label(ctx, s.label, s.end == null ? x2 - 6 : Math.max(x1, 0) + 4, (y1 + y2) / 2, c.text, s.end == null);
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

  // ---- 設定：圖層開關（上方膠囊）與參數面板（右側） -------------------------
  let modules = [];
  let settings = { enabled: [], params: {} };
  const chips = document.getElementById('layers');
  const panel = document.getElementById('panel');
  const body = document.getElementById('panel-body');
  const gear = document.getElementById('gear');

  function setPanel(open) {
    panel.hidden = !open;
    gear.setAttribute('aria-expanded', String(open));
    document.getElementById('chart-wrap').classList.toggle('with-panel', open); // 寬螢幕時讓出空間，最新 K 不被遮住
  }
  gear.addEventListener('click', () => setPanel(panel.hidden));
  document.getElementById('panel-close').addEventListener('click', () => setPanel(false));
  document.addEventListener('keydown', (e) => { if (e.key === 'Escape') setPanel(false); });

  async function post(url, data) {
    const res = await fetch(url, { method: 'POST', headers: { 'Content-Type': 'application/json' }, body: JSON.stringify(data) });
    return res.json();
  }
  async function apply(patch, url = '/api/settings') {
    try { settings = await post(url, patch); } catch (_) { return; }
    render();
    refresh();
  }
  const isOn = (k) => settings.enabled.includes(k);
  const toggle = (k, on) => apply({ enabled: modules.map((m) => m.key).filter((x) => (x === k ? on : isOn(x))) });

  function render() {
    // 上方膠囊
    chips.innerHTML = '';
    for (const m of modules) {
      const lab = document.createElement('label');
      lab.className = 'layer';
      const cb = document.createElement('input');
      cb.type = 'checkbox';
      cb.checked = isOn(m.key);
      cb.addEventListener('change', () => toggle(m.key, cb.checked));
      lab.append(cb, document.createTextNode(m.name));
      chips.append(lab);
    }
    // 參數面板：輸入中的欄位不重畫，避免游標跳掉
    if (body.contains(document.activeElement) && document.activeElement.tagName === 'INPUT' && document.activeElement.type === 'number') {
      body.querySelectorAll('.mod').forEach((sec) => sec.classList.toggle('off', !isOn(sec.dataset.key)));
      body.querySelectorAll('.mod-on').forEach((cb) => (cb.checked = isOn(cb.dataset.key)));
      return;
    }
    body.innerHTML = '';
    for (const m of modules) {
      const sec = document.createElement('section');
      sec.className = 'mod' + (isOn(m.key) ? '' : ' off');
      sec.dataset.key = m.key;
      const head = document.createElement('div');
      head.className = 'mod-head';
      const lab = document.createElement('label');
      const cb = document.createElement('input');
      cb.type = 'checkbox';
      cb.className = 'mod-on';
      cb.dataset.key = m.key;
      cb.checked = isOn(m.key);
      cb.addEventListener('change', () => toggle(m.key, cb.checked));
      const name = document.createElement('span');
      name.textContent = m.name;
      lab.append(cb, name);
      const reset = document.createElement('button');
      reset.type = 'button';
      reset.className = 'link';
      reset.textContent = '恢復預設';
      reset.addEventListener('click', () => apply({ module: m.key }, '/api/settings/reset'));
      head.append(lab, reset);
      sec.append(head);
      for (const p of m.params) sec.append(field(m.key, p, settings.params[m.key]?.[p.key] ?? p.default));
      body.append(sec);
    }
  }

  const pending = {};
  let timer = null;
  function queue(mod, key, value) {
    (pending[mod] ||= {})[key] = value;
    clearTimeout(timer);
    timer = setTimeout(() => {
      const params = { ...pending };
      for (const k of Object.keys(pending)) delete pending[k];
      apply({ params });
    }, 400);
  }

  function field(mod, p, value) {
    const row = document.createElement('div');
    row.className = 'field';
    const id = `p-${mod}-${p.key}`;
    const lab = document.createElement('label');
    lab.htmlFor = id;
    lab.textContent = p.label;
    let input;
    if (p.type === 'bool') {
      row.classList.add('bool');
      input = document.createElement('input');
      input.type = 'checkbox';
      input.checked = !!value;
      input.addEventListener('change', () => queue(mod, p.key, input.checked));
      row.append(input, lab);
    } else {
      input = document.createElement('input');
      input.type = 'number';
      Object.assign(input, { min: p.min, max: p.max, step: p.step ?? (p.type === 'int' ? 1 : 0.1), value });
      input.addEventListener('input', () => { if (input.value !== '' && input.checkValidity()) queue(mod, p.key, Number(input.value)); });
      input.addEventListener('blur', () => { input.value = settings.params[mod]?.[p.key] ?? value; });
      const range = document.createElement('span');
      range.className = 'range';
      range.textContent = `${p.min}～${p.max}`;
      row.append(lab, input, range);
    }
    input.id = id;
    if (p.help) {
      const h = document.createElement('div');
      h.className = 'help';
      h.textContent = p.help;
      row.append(h);
    }
    return row;
  }

  async function init() {
    try {
      [modules, settings] = await Promise.all([
        fetch('/api/modules').then((r) => r.json()),
        fetch('/api/settings').then((r) => r.json()),
      ]);
    } catch (_) { return; }
    render();
    refresh();
  }

  // ---- 取圖形 ---------------------------------------------------------------
  let seq = 0;
  async function refresh() {
    const my = ++seq;
    const tf = tx.tf;
    let data = { overlays: {} };
    try {
      data = await (await fetch(`/api/overlays?tf=${tf}`)).json();
    } catch (_) { return; }
    if (my !== seq || tf !== tx.tf) return; // 已有較新的請求
    const all = Object.values(data.overlays || {}).flat();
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

  init();
})();
