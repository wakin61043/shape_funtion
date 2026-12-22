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
    'conf-bull': { stroke: '#ff4d6d', text: '#ff4d6d' },
    'conf-bear': { stroke: '#1fd17f', text: '#1fd17f' },
    // 破壞塊：顏色依新角色（支撐紅、壓力綠），斜線感用較淡的填色區分
    'bb-bull': { stroke: 'rgba(229,72,77,0.6)', fill: 'rgba(229,72,77,0.06)', text: '#ff8a8e', dash: [6, 3] },
    'bb-bear': { stroke: 'rgba(47,163,107,0.6)', fill: 'rgba(47,163,107,0.06)', text: '#5fd39a', dash: [6, 3] },
    // 市場結構
    'ms-bos-bull': { stroke: 'rgba(255,122,127,0.85)', text: '#ff7a7f' },
    'ms-bos-bear': { stroke: 'rgba(79,209,139,0.85)', text: '#4fd18b' },
    'ms-choch-bull': { stroke: '#ff5c63', text: '#ff5c63', width: 2 },
    'ms-choch-bear': { stroke: '#2fd17a', text: '#2fd17a', width: 2 },
    'ms-swing': { text: '#b8c0cc' },
    'ms-trend-bull': { text: '#ff7a7f', offset: 26 },
    'ms-trend-bear': { text: '#4fd18b', offset: 26 },
    // FVG
    'fvg-bull': { stroke: 'rgba(255,128,171,0.55)', fill: 'rgba(255,128,171,0.12)', text: '#ff9ec0' },
    'fvg-bear': { stroke: 'rgba(77,208,225,0.55)', fill: 'rgba(77,208,225,0.12)', text: '#7fe0ec' },
    'fvg-ce': { stroke: 'rgba(200,200,210,0.45)' },
    'ifvg-bull': { stroke: 'rgba(255,128,171,0.7)', fill: 'rgba(255,128,171,0.05)', text: '#ff9ec0', dash: [2, 3] },
    'ifvg-bear': { stroke: 'rgba(77,208,225,0.7)', fill: 'rgba(77,208,225,0.05)', text: '#7fe0ec', dash: [2, 3] },
    // 流動性
    'liq-eqh': { stroke: 'rgba(196,132,255,0.9)', text: '#c484ff' },
    'liq-eql': { stroke: 'rgba(196,132,255,0.9)', text: '#c484ff' },
    'liq-taken': { stroke: 'rgba(140,120,170,0.5)', text: '#8c78aa' },
    'liq-session': { stroke: 'rgba(220,220,230,0.6)', text: '#dcdce6' },
    'liq-sweep-high': { text: '#c484ff' },
    'liq-sweep-low': { text: '#c484ff' },
    // 溢價折價／OTE
    'pd-premium': { stroke: 'rgba(0,0,0,0)', fill: 'rgba(47,163,107,0.05)', text: '#5fd39a', labelLeft: true },
    'pd-discount': { stroke: 'rgba(0,0,0,0)', fill: 'rgba(229,72,77,0.05)', text: '#ff8a8e', labelLeft: true },
    'pd-eq': { stroke: 'rgba(200,200,210,0.6)', text: '#c8c8d2' },
    'pd-ote': { stroke: 'rgba(230,195,74,0.7)', fill: 'rgba(230,195,74,0.10)', text: '#e6c34a' },
    'pd-ote-line': { stroke: 'rgba(230,195,74,0.9)', text: '#e6c34a' },
    // VWAP
    'vwap': { stroke: '#f5d76e', text: '#f5d76e', width: 1.5 },
    'vwap-band1': { stroke: 'rgba(245,215,110,0.5)', text: 'rgba(245,215,110,0.8)', width: 1 },
    'vwap-band2': { stroke: 'rgba(245,215,110,0.3)', text: 'rgba(245,215,110,0.6)', width: 1 },
    'orb': { stroke: 'rgba(130,170,255,0.5)', fill: 'rgba(130,170,255,0.05)', text: '#a0bfff', dash: [4, 4] },
  };
  // 淺色配色時，原本偏白、偏淡的顏色在白底上看不到，改用較深的顏色
  const LIGHT = {
    'fib': { stroke: 'rgba(90,100,115,0.6)', text: '#5a6473' },
    'fib-key': { stroke: 'rgba(184,134,11,0.95)', text: '#a0740a' },
    'fib-leg': { stroke: 'rgba(90,100,115,0.5)', text: '#5a6473' },
    'sr-res': { stroke: 'rgba(214,120,0,0.6)', fill: 'rgba(255,166,61,0.10)', text: '#c46a00' },
    'sr-sup': { stroke: 'rgba(31,91,216,0.55)', fill: 'rgba(31,91,216,0.07)', text: '#1f5bd8' },
    'ms-swing': { text: '#5a6473' },
    'fvg-ce': { stroke: 'rgba(90,100,115,0.5)' },
    'fvg-bear': { stroke: 'rgba(0,150,170,0.6)', fill: 'rgba(0,170,190,0.10)', text: '#00879a' },
    'ifvg-bear': { stroke: 'rgba(0,150,170,0.7)', fill: 'rgba(0,170,190,0.05)', text: '#00879a', dash: [2, 3] },
    'liq-session': { stroke: 'rgba(60,70,85,0.6)', text: '#3c4655' },
    'liq-eqh': { stroke: 'rgba(140,60,220,0.9)', text: '#8c3cdc' },
    'liq-eql': { stroke: 'rgba(140,60,220,0.9)', text: '#8c3cdc' },
    'liq-sweep-high': { text: '#8c3cdc' },
    'liq-sweep-low': { text: '#8c3cdc' },
    'pd-eq': { stroke: 'rgba(90,100,115,0.6)', text: '#5a6473' },
    'pd-ote': { stroke: 'rgba(184,134,11,0.7)', fill: 'rgba(230,195,74,0.15)', text: '#a0740a' },
    'pd-ote-line': { stroke: 'rgba(184,134,11,0.9)', text: '#a0740a' },
    'vwap': { stroke: '#c79a00', text: '#a07c00', width: 1.5 },
    'vwap-band1': { stroke: 'rgba(199,154,0,0.55)', text: 'rgba(160,124,0,0.9)', width: 1 },
    'vwap-band2': { stroke: 'rgba(199,154,0,0.35)', text: 'rgba(160,124,0,0.7)', width: 1 },
    'orb': { stroke: 'rgba(31,91,216,0.5)', fill: 'rgba(31,91,216,0.05)', text: '#1f5bd8', dash: [4, 4] },
  };
  const st = (k) => (tx.theme === 'light' && LIGHT[k]) || STYLE[k] || { stroke: '#888', fill: 'rgba(136,136,136,0.1)', text: '#aaa' };
  let labelBg = 'rgba(14,17,22,0.75)';
  const updateLabelBg = () => { labelBg = tx.color('--label-bg') + 'bf'; };
  updateLabelBg();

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
        // 「延伸到最新」的圖形：即時模式畫到畫布右緣；拖回過去時畫到分析截止那根 K 為止
        let W = mediaSize.width;
        if (anchor !== null) {
          const xa = ts.timeToCoordinate(anchor);
          if (xa !== null) W = Math.min(W, xa + ts.options().barSpacing / 2);
        }
        ctx.save();
        ctx.font = '11px "Microsoft JhengHei", "PingFang TC", sans-serif';
        ctx.textBaseline = 'middle';
        const slots = []; // 右側對齊的標籤已佔用的高度，避免疊在一起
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
              ctx.setLineDash(s.faded ? [3, 3] : c.dash || []);
              ctx.strokeRect(x1 + 0.5, y1 + 0.5, x2 - x1, y2 - y1);
              ctx.globalAlpha = 1;
            } else if (s.label) {
              const right = s.end == null && !c.labelLeft;
              label(ctx, s.label, right ? x2 - 6 : Math.max(x1, 0) + 4, c.labelLeft ? Math.min(y1, y2) + 10 : (y1 + y2) / 2, c.text, right, right && slots);
            }
          } else if (!back && s.kind === 'hline') {
            const x1 = X(s.start, W), x2 = X(s.end, W), y = Y(s.price);
            if (x1 == null || x2 == null || y == null) continue;
            line(ctx, [[x1, y], [x2, y]], c.stroke, s.dashed, c.width || (s.style === 'fib-key' ? 1.5 : 1));
            if (s.label) label(ctx, s.label, s.end == null ? x2 - 6 : x2 + 4, y - 7, c.text, s.end == null, s.end == null && slots);
          } else if (!back && s.kind === 'polyline') {
            const pts = s.points.map(([t, p]) => [X(t, W), Y(p)]);
            if (pts.some(([x, y]) => x == null || y == null)) continue;
            line(ctx, pts, c.stroke, s.dashed, c.width || 1.5);
            if (s.label) label(ctx, s.label, pts[pts.length - 1][0] + 4, pts[pts.length - 1][1], c.text, false);
          } else if (!back && s.kind === 'text') {
            const x = X(s.time, W), y = Y(s.price);
            if (x == null || y == null) continue;
            const off = c.offset || 12;
            const w = ctx.measureText(s.text).width;
            label(ctx, s.text, x - w / 2, s.above ? y - off : y + off, c.text, false);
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
  function label(ctx, text, x, y, color, alignRight, slots) {
    const w = ctx.measureText(text).width;
    if (slots) {
      // 依序試 y、y+16、y-16、y+32…，找一個不和已放好的標籤重疊的位置
      for (let i = 0; i < 60; i++) {
        const cand = y + (i % 2 ? 1 : -1) * Math.ceil(i / 2) * 16;
        if (slots.every((v) => Math.abs(v - cand) >= 16)) { y = cand; break; }
      }
      slots.push(y);
    }
    const left = alignRight ? x - w : x;
    ctx.fillStyle = labelBg;
    ctx.fillRect(left - 3, y - 8, w + 6, 16);
    ctx.fillStyle = color;
    ctx.fillText(text, left, y);
  }

  const prim = new OverlayPrimitive();
  candles.attachPrimitive(prim);
  const markers = LWC.createSeriesMarkers(candles, []);

  // ---- 設定：圖層開關與參數都在「分析設定」面板裡 ------------------------------
  let modules = [];
  let settings = { enabled: [], params: {} };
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
    tx.remember(settings);
    render();
    refresh();
  }
  const isOn = (k) => settings.enabled.includes(k);
  const toggle = (k, on) => apply({ enabled: modules.map((m) => m.key).filter((x) => (x === k ? on : isOn(x))) });

  function render() {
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
      // 等主程式確認過設定（雲端主機重啟時會先用手機上記住的設定補回）
      [modules, settings] = await Promise.all([fetch('/api/modules').then((r) => r.json()), tx.ready]);
    } catch (_) { return; }
    if (!settings) return;
    render();
    refresh();
  }

  // ---- 分析截止點：跟著畫面右緣走 -------------------------------------------
  // 圖拖回過去時，圖層改用「畫面右緣那根 K 以前」的資料計算，就像當時即時看盤看到的樣子；
  // 拖回最新（最後一根完成的 K 在畫面內）就恢復即時模式。
  let anchor = null; // 畫面右緣 K 棒時間；null = 即時
  const anchorEl = document.getElementById('anchor');
  const fmt = (t) => {
    const d = new Date(t * 1000), p = (n) => String(n).padStart(2, '0');
    const day = `${d.getUTCFullYear()}/${p(d.getUTCMonth() + 1)}/${p(d.getUTCDate())}`;
    return typeof tx.tf === 'string' ? day : `${day} ${p(d.getUTCHours())}:${p(d.getUTCMinutes())}`; // 日週月 K 不顯示時間
  };
  function viewAnchor() {
    const r = chart.timeScale().getVisibleLogicalRange();
    const bars = tx.bars();
    if (!r || bars.length < 2) return null;
    const idx = Math.floor(r.to);
    if (idx >= bars.length - 2) return null; // 最後一根完成的 K 在畫面內 → 即時
    return bars[Math.max(idx, 0)].time;
  }
  function showAnchor() {
    anchorEl.hidden = anchor === null;
    if (anchor !== null) anchorEl.textContent = `圖層分析至 ${fmt(anchor)}・按此回到最新`;
  }
  anchorEl.addEventListener('click', () => chart.timeScale().scrollToPosition(chart.timeScale().options().rightOffset, false));
  let rangeTimer = null;
  chart.timeScale().subscribeVisibleLogicalRangeChange(() => {
    clearTimeout(rangeTimer);
    rangeTimer = setTimeout(() => {
      const next = viewAnchor();
      if (next === anchor) return;
      anchor = next;
      showAnchor();
      refresh();
    }, 250);
  });

  // ---- 取圖形 ---------------------------------------------------------------
  let seq = 0;
  async function refresh() {
    const my = ++seq;
    const tf = tx.tf;
    const until = anchor;
    let data = { overlays: {} };
    try {
      data = await (await fetch(tx.api(`/api/overlays?tf=${tf}` + (until !== null ? `&until=${until}` : '')))).json();
    } catch (_) { return; }
    if (my !== seq || tf !== tx.tf || until !== anchor) return; // 已有較新的請求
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
    anchor = viewAnchor();
    showAnchor();
    refresh();
  });
  tx.onBars.push((tf, list) => {
    // 只有新 K 棒出現（上一根完成）才重算
    const newest = list.reduce((m, b) => Math.max(m, b.time), lastTime ?? 0);
    // 拖回過去時分析截止點固定，新 K 不影響結果，不必重算
    if (lastTime !== null && newest > lastTime && anchor === null) refresh();
    lastTime = newest;
  });

  tx.onTheme.push(() => {
    updateLabelBg();
    prim.set(prim.shapes);
    refresh(); // 標記（箭頭）顏色也要換
  });

  init();
})();
