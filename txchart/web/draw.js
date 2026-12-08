/* 手動繪圖：趨勢線、射線、延伸線、水平線、水平射線、垂直線、平行通道、矩形、斐波那契回撤、文字。
   點用（K 棒時間, 價格）記錄，所有週期共用，存在設定裡（重開、換裝置都在）。
   操作：選工具後在圖上點起點、終點（也可以按住拖曳）；游標模式下點圖形可選取、拖曳移動或拉端點，
   Delete 刪除選取、Esc 取消。手機一樣用點的。 */
(() => {
  const tx = window.txchart;
  const { chart, candles } = tx;
  const wrap = document.getElementById('chart-wrap');
  const host = document.getElementById('chart');
  const bar = document.getElementById('drawbar');
  const toggleBtn = document.getElementById('draw-toggle');

  // ---- 工具定義 -------------------------------------------------------------
  const NEED = { trend: 2, ray: 2, xline: 2, hline: 1, hray: 1, vline: 1, channel: 3, rect: 2, fib: 2, text: 1 };
  const ICON = {
    cursor: '<path d="M6 3l11 9-5 .8 3 6.2-2.2 1-3-6.2L6 17z"/>',
    trend: '<path d="M5 19L19 5"/><circle cx="5" cy="19" r="1.8"/><circle cx="19" cy="5" r="1.8"/>',
    ray: '<path d="M5 18L21 6"/><circle cx="5" cy="18" r="1.8"/><circle cx="13" cy="12" r="1.8"/>',
    xline: '<path d="M2 20L22 4"/><circle cx="9" cy="14.4" r="1.8"/><circle cx="15" cy="9.6" r="1.8"/>',
    hline: '<path d="M2 12h20"/><circle cx="12" cy="12" r="1.8"/>',
    hray: '<path d="M6 12h16"/><circle cx="5" cy="12" r="1.8"/>',
    vline: '<path d="M12 2v20"/><circle cx="12" cy="12" r="1.8"/>',
    channel: '<path d="M3 14L15 5M9 20l12-9"/><path d="M6 17l12-9" stroke-dasharray="2 2"/>',
    rect: '<rect x="4" y="6" width="16" height="12" rx="1"/>',
    fib: '<path d="M3 5h18M3 9.5h18M3 13h18M3 19h18"/><path d="M5 19L19 5" stroke-dasharray="2 2"/>',
    text: '<path d="M6 5h12M12 5v14M9 19h6"/>',
    magnet: '<path d="M6 4v8a6 6 0 0 0 12 0V4"/><path d="M6 8h3M15 8h3"/>',
    del: '<path d="M6 6l12 12M18 6L6 18"/>',
    clear: '<path d="M5 7h14M9 7V4h6v3M7 7l1 13h8l1-13M10.5 11v5.5M13.5 11v5.5"/>',
  };
  const TOOLS = [
    ['cursor', '游標（選取、移動）'],
    null,
    ['trend', '趨勢線'], ['ray', '射線'], ['xline', '延伸線'],
    ['hline', '水平線'], ['hray', '水平射線'], ['vline', '垂直線'],
    null,
    ['channel', '平行通道'], ['rect', '矩形'], ['fib', '斐波那契回撤'], ['text', '文字'],
  ];
  const HINT = {
    trend: '點起點、再點終點（或按住拖曳）', ray: '點起點、再點方向', xline: '點兩點決定直線',
    hline: '點一下放水平線', hray: '點一下放水平射線', vline: '點一下放垂直線',
    channel: '點兩點畫中軸線，第三點決定通道寬度', rect: '點兩個對角', fib: '點起點（波段起點）、再點終點',
    text: '點一下放文字',
  };
  const FIB = [0, 0.236, 0.382, 0.5, 0.618, 0.786, 1];

  // ---- 狀態 -----------------------------------------------------------------
  let drawings = [];
  let tool = 'cursor';
  let pending = null; // 畫到一半：{ type, points }
  let hover = null; // 游標位置（預覽用）
  let selected = null; // 選取中的 id
  let drag = null;
  let block = false; // true 時不讓圖表收到按下事件（避免一邊畫一邊拖動圖）
  let magnet = false;
  let color = null;
  let width = 1;

  const layout = tx.layout || {};
  const saveLayout = tx.saveLayout || (() => {});
  magnet = !!layout.magnet;
  width = layout.drawWidth || 1;

  // ---- 座標換算（時間 ↔ 邏輯索引 ↔ 像素） ------------------------------------
  const ts = chart.timeScale();
  const step = () => {
    const tf = tx.tf;
    return tf === 'D' ? 86400 : tf === 'W' ? 604800 : tf === 'M' ? 2592000 : Number(tf) * 60;
  };
  function timeToLogical(t) {
    const a = tx.chartTimes, n = a.length;
    if (!n) return null;
    if (t <= a[0]) return (t - a[0]) / step();
    if (t >= a[n - 1]) return n - 1 + (t - a[n - 1]) / step();
    let lo = 0, hi = n - 1;
    while (hi - lo > 1) { const m = (lo + hi) >> 1; if (a[m] <= t) lo = m; else hi = m; }
    return lo + (t - a[lo]) / (a[hi] - a[lo]);
  }
  function logicalToTime(l) {
    const a = tx.chartTimes, n = a.length;
    const i = Math.round(l);
    if (!n) return null;
    if (i < 0) return a[0] + i * step();
    if (i >= n) return a[n - 1] + (i - n + 1) * step();
    return a[i];
  }
  const X = (t) => { const l = timeToLogical(t); return l === null ? null : ts.logicalToCoordinate(l); };
  const Y = (p) => candles.priceToCoordinate(p);
  function pointAt(x, y) {
    const l = ts.coordinateToLogical(x);
    let p = candles.coordinateToPrice(y);
    if (l === null || p === null) return null;
    const t = logicalToTime(l);
    if (magnet) {
      const b = tx.barAt(t);
      if (b) p = [b.open, b.high, b.low, b.close].reduce((m, v) => (Math.abs(v - p) < Math.abs(m - p) ? v : m));
    }
    return { t, p: Math.round(p) };
  }

  // ---- 繪製 -----------------------------------------------------------------
  const contrast = (hex) => {
    const n = parseInt(hex.slice(1), 16);
    return ((n >> 16) * 299 + ((n >> 8) & 255) * 587 + (n & 255) * 114) / 1000 > 150 ? '#000000' : '#ffffff';
  };
  const alpha = (hex, a) => hex + Math.round(a * 255).toString(16).padStart(2, '0');
  const fmtP = (p) => Number(p).toLocaleString('en-US', { maximumFractionDigits: 1 });
  const FONT = '12px "Microsoft JhengHei", "PingFang TC", sans-serif';

  // 兩點連線延伸到畫布邊緣（ray 只往第二點方向延伸）
  function extend(x1, y1, x2, y2, W, H, both) {
    const dx = x2 - x1, dy = y2 - y1;
    if (!dx && !dy) return [[x1, y1], [x2, y2]];
    const far = (W + H) * 4 / Math.hypot(dx, dy);
    const a = both ? [x1 - dx * far, y1 - dy * far] : [x1, y1];
    return [a, [x1 + dx * far, y1 + dy * far]];
  }

  // 一個圖形的幾何：線段（給繪製與點選）、填色區、文字、端點
  function geometry(d, W, H) {
    const P = d.points.map((pt) => [X(pt.t), Y(pt.p)]);
    if (P.some(([x, y]) => x === null || y === null)) return null;
    const g = { segs: [], fills: [], labels: [], handles: P, dashed: [] };
    const [a, b, c] = P;
    switch (d.type) {
      case 'trend': g.segs.push([a, b]); break;
      case 'ray': g.segs.push(extend(a[0], a[1], b[0], b[1], W, H, false)); break;
      case 'xline': g.segs.push(extend(a[0], a[1], b[0], b[1], W, H, true)); break;
      case 'hline':
        g.segs.push([[0, a[1]], [W, a[1]]]);
        if (d.text) g.labels.push({ text: d.text, x: 8, y: a[1] - 10 });
        break;
      case 'hray':
        g.segs.push([a, [W, a[1]]]);
        g.labels.push({ text: (d.text ? d.text + '  ' : '') + fmtP(d.points[0].p), x: a[0] + 6, y: a[1] - 10 });
        break;
      case 'vline': g.segs.push([[a[0], 0], [a[0], H]]); break;
      case 'rect': {
        const r = [[a[0], a[1]], [b[0], a[1]], [b[0], b[1]], [a[0], b[1]]];
        g.fills.push(r);
        g.segs.push([r[0], r[1]], [r[1], r[2]], [r[2], r[3]], [r[3], r[0]]);
        break;
      }
      case 'channel': {
        if (!c) { g.segs.push([a, b]); break; }
        // 第三點決定平移量：第三點與中軸線在同一時間的價差（以像素算）
        const k = b[0] === a[0] ? 0 : (b[1] - a[1]) / (b[0] - a[0]);
        const off = c[1] - (a[1] + k * (c[0] - a[0]));
        const a2 = [a[0], a[1] + off], b2 = [b[0], b[1] + off];
        g.segs.push([a, b], [a2, b2]);
        g.dashed.push([[a[0], a[1] + off / 2], [b[0], b[1] + off / 2]]);
        g.fills.push([a, b, b2, a2]);
        g.handles = [a, b, [(a2[0] + b2[0]) / 2, (a2[1] + b2[1]) / 2]];
        break;
      }
      case 'fib': {
        const x1 = Math.min(a[0], b[0]), x2 = Math.max(a[0], b[0]);
        const p1 = d.points[0].p, p2 = d.points[1].p;
        g.dashed.push([a, b]);
        const ys = [];
        for (const lv of FIB) {
          const price = p2 + (p1 - p2) * lv;
          const y = Y(price);
          if (y === null) continue;
          ys.push(y);
          g.segs.push([[x1, y], [x2, y]]);
          g.labels.push({ text: `${lv} (${fmtP(price)})`, x: x1 + 4, y: y - 8, small: true });
        }
        if (ys.length) g.fills.push([[x1, Math.min(...ys)], [x2, Math.min(...ys)], [x2, Math.max(...ys)], [x1, Math.max(...ys)]]);
        break;
      }
      case 'text': g.labels.push({ text: d.text || '文字', x: a[0], y: a[1], box: true }); break;
    }
    return g;
  }

  function paint(ctx, d, W, H, isSel) {
    const g = geometry(d, W, H);
    if (!g) return;
    const col = d.color || color;
    ctx.lineWidth = d.width || 1;
    ctx.strokeStyle = col;
    for (const poly of g.fills) {
      ctx.fillStyle = alpha(col, d.type === 'fib' ? 0.06 : 0.14);
      ctx.beginPath();
      poly.forEach(([x, y], i) => (i ? ctx.lineTo(x, y) : ctx.moveTo(x, y)));
      ctx.closePath();
      ctx.fill();
    }
    for (const [p, q] of g.segs) {
      ctx.beginPath(); ctx.moveTo(p[0], p[1]); ctx.lineTo(q[0], q[1]); ctx.stroke();
    }
    ctx.setLineDash([4, 4]);
    ctx.lineWidth = 1;
    for (const [p, q] of g.dashed) {
      ctx.strokeStyle = alpha(col, 0.7);
      ctx.beginPath(); ctx.moveTo(p[0], p[1]); ctx.lineTo(q[0], q[1]); ctx.stroke();
    }
    ctx.setLineDash([]);
    ctx.font = FONT;
    ctx.textBaseline = 'middle';
    for (const l of g.labels) {
      if (l.box) {
        ctx.font = '13px "Microsoft JhengHei", "PingFang TC", sans-serif';
        const w = ctx.measureText(l.text).width;
        ctx.fillStyle = alpha(tx.color('--label-bg'), 0.8);
        ctx.fillRect(l.x - 3, l.y - 10, w + 6, 20);
        ctx.fillStyle = col;
        ctx.fillText(l.text, l.x, l.y);
        ctx.font = FONT;
      } else {
        ctx.fillStyle = col;
        ctx.globalAlpha = l.small ? 0.9 : 1;
        ctx.fillText(l.text, l.x, l.y);
        ctx.globalAlpha = 1;
      }
    }
    if (isSel) {
      for (const [x, y] of g.handles) {
        ctx.beginPath();
        ctx.arc(x, y, 4.5, 0, Math.PI * 2);
        ctx.fillStyle = tx.color('--bg');
        ctx.fill();
        ctx.lineWidth = 1.5;
        ctx.strokeStyle = col;
        ctx.stroke();
      }
    }
  }

  class DrawPrimitive {
    constructor() {
      this._req = null;
      const self = this;
      this._view = { zOrder: () => 'top', renderer: () => ({ draw: (t) => self._draw(t) }) };
    }
    attached(p) { this._req = p.requestUpdate; }
    detached() { this._req = null; }
    updateAllViews() {}
    paneViews() { return [this._view]; }
    // 水平線、水平射線在右側價格軸標出價格
    priceAxisViews() {
      return drawings.filter((d) => d.type === 'hline' || d.type === 'hray').map((d) => ({
        coordinate: () => Y(d.points[0].p) ?? -100,
        text: () => fmtP(d.points[0].p),
        textColor: () => contrast(d.color),
        backColor: () => d.color,
        visible: () => true,
        tickVisible: () => true,
      }));
    }
    update() { this._req && this._req(); }
    _draw(target) {
      target.useMediaCoordinateSpace(({ context: ctx, mediaSize }) => {
        const W = mediaSize.width, H = mediaSize.height;
        ctx.save();
        for (const d of drawings) paint(ctx, d, W, H, d.id === selected);
        if (pending) {
          const pts = hover ? [...pending.points, hover] : pending.points;
          const d = { type: pending.type, points: pts, color, width };
          if (pts.length >= Math.min(2, NEED[pending.type])) paint(ctx, d, W, H, true);
          else paint(ctx, { ...d, type: 'trend', points: [pts[0], pts[0]] }, W, H, true);
        }
        ctx.restore();
      });
    }
  }
  const prim = new DrawPrimitive();
  candles.attachPrimitive(prim);
  const redraw = () => prim.update();

  // ---- 點選 -----------------------------------------------------------------
  function segDist(px, py, [x1, y1], [x2, y2]) {
    const dx = x2 - x1, dy = y2 - y1;
    const L = dx * dx + dy * dy;
    let u = L ? ((px - x1) * dx + (py - y1) * dy) / L : 0;
    u = Math.max(0, Math.min(1, u));
    return Math.hypot(px - (x1 + u * dx), py - (y1 + u * dy));
  }
  function inside(px, py, poly) {
    let hit = false;
    for (let i = 0, j = poly.length - 1; i < poly.length; j = i++) {
      const [xi, yi] = poly[i], [xj, yj] = poly[j];
      if ((yi > py) !== (yj > py) && px < ((xj - xi) * (py - yi)) / (yj - yi) + xi) hit = !hit;
    }
    return hit;
  }
  function hitTest(x, y, tol) {
    const W = host.clientWidth, H = host.clientHeight;
    // 選取中的先看端點
    for (let k = drawings.length - 1; k >= 0; k--) {
      const d = drawings[k];
      const g = geometry(d, W, H);
      if (!g) continue;
      if (d.id === selected) {
        const i = g.handles.findIndex(([hx, hy]) => Math.hypot(hx - x, hy - y) <= tol + 3);
        if (i >= 0) return { d, handle: i };
      }
    }
    for (let k = drawings.length - 1; k >= 0; k--) {
      const d = drawings[k];
      const g = geometry(d, W, H);
      if (!g) continue;
      if (g.segs.some(([p, q]) => segDist(x, y, p, q) <= tol)) return { d };
      if (g.fills.some((poly) => inside(x, y, poly))) return { d };
      if (d.type === 'text') {
        const [tx0, ty0] = g.handles[0];
        const ctx = document.createElement('canvas').getContext('2d');
        ctx.font = '13px sans-serif';
        const w = ctx.measureText(d.text || '文字').width;
        if (x >= tx0 - 4 && x <= tx0 + w + 4 && Math.abs(y - ty0) <= 12) return { d };
      }
    }
    return null;
  }

  // ---- 儲存 -----------------------------------------------------------------
  let saveTimer = null;
  function save() {
    clearTimeout(saveTimer);
    saveTimer = setTimeout(() => tx.saveSettings({ drawings }), 500);
    updateButtons();
  }
  let seq = 0;
  const newId = () => 'd' + Date.now().toString(36) + (seq++).toString(36);

  function finish() {
    const d = { id: newId(), type: pending.type, points: pending.points, color, width, text: '' };
    pending = null;
    hover = null;
    drawings.push(d);
    selected = d.id;
    setTool('cursor');
    if (d.type === 'text') editText(d, true);
    save();
    redraw();
  }

  // ---- 文字輸入 -------------------------------------------------------------
  function editText(d, isNew) {
    const x = X(d.points[0].t), y = Y(d.points[0].p);
    if (x === null || y === null) return;
    const input = Object.assign(document.createElement('input'), { className: 'text-edit', value: d.text || '', placeholder: '輸入文字，Enter 完成' });
    input.style.left = `${Math.min(x, host.clientWidth - 160)}px`;
    input.style.top = `${y - 14}px`;
    wrap.append(input);
    let done = false;
    // 等這次點擊的事件跑完再聚焦，不然馬上就失焦被當成輸入完成
    setTimeout(() => {
      input.focus();
      input.addEventListener('blur', () => end(true));
    }, 60);
    const end = (ok) => {
      if (done) return;
      done = true;
      input.remove();
      const v = input.value.trim().slice(0, 200);
      if (ok && v) d.text = v;
      else if (isNew && !v) drawings = drawings.filter((x) => x !== d);
      save();
      redraw();
    };
    input.addEventListener('keydown', (e) => {
      e.stopPropagation();
      if (e.key === 'Enter') end(true);
      if (e.key === 'Escape') end(false);
    });
  }

  // ---- 指標事件 -------------------------------------------------------------
  const local = (e) => {
    const r = host.getBoundingClientRect();
    return [e.clientX - r.left, e.clientY - r.top];
  };
  // 圖表的平移是聽 mousedown／touchstart；畫圖或拖曳圖形時在外層攔下來
  for (const type of ['mousedown', 'touchstart']) {
    host.addEventListener(type, (e) => { if (block) e.stopPropagation(); }, { capture: true });
  }
  let downAt = null;
  host.addEventListener('pointerdown', (e) => {
    if (e.button > 0) return;
    const [x, y] = local(e);
    if (x > ts.width() || y > chart.panes()[0].getHeight()) return; // 價格軸、成交量區：交給圖表
    const tol = e.pointerType === 'touch' ? 14 : 7;
    if (tool !== 'cursor') {
      block = true;
      const pt = pointAt(x, y);
      if (!pt) return;
      if (!pending) pending = { type: tool, points: [] };
      pending.points.push(pt);
      hover = pt;
      downAt = { x, y, id: e.pointerId };
      host.setPointerCapture(e.pointerId);
      if (pending.points.length >= NEED[pending.type]) finish();
      redraw();
      return;
    }
    const hit = hitTest(x, y, tol);
    if (!hit) {
      block = false;
      if (selected) { selected = null; updateButtons(); redraw(); }
      return;
    }
    block = true;
    selected = hit.d.id;
    updateButtons();
    const start = pointAt(x, y);
    drag = {
      d: hit.d, handle: hit.handle, start, moved: false, x, y,
      orig: hit.d.points.map((p) => ({ l: timeToLogical(p.t), p: p.p })),
      startL: ts.coordinateToLogical(x), startP: candles.coordinateToPrice(y),
    };
    host.setPointerCapture(e.pointerId);
    redraw();
  }, { capture: true });

  host.addEventListener('pointermove', (e) => {
    const [x, y] = local(e);
    if (drag) {
      if (!drag.moved && Math.hypot(x - drag.x, y - drag.y) < 3) return;
      drag.moved = true;
      const d = drag.d;
      if (drag.handle !== undefined) {
        const pt = pointAt(x, y);
        if (!pt) return;
        if (d.type === 'channel' && drag.handle === 2) {
          d.points[2] = pt;
        } else {
          d.points[drag.handle] = pt;
        }
      } else {
        const l = ts.coordinateToLogical(x), p = candles.coordinateToPrice(y);
        if (l === null || p === null) return;
        const dl = Math.round(l - drag.startL), dp = p - drag.startP;
        d.points = drag.orig.map((o) => ({ t: logicalToTime(o.l + dl), p: Math.round(o.p + dp) }));
      }
      redraw();
      return;
    }
    if (pending) {
      hover = pointAt(x, y);
      redraw();
      return;
    }
    if (tool === 'cursor' && e.pointerType === 'mouse') {
      wrap.classList.toggle('over-drawing', !!hitTest(x, y, 7));
    }
  }, { capture: true });

  const up = (e) => {
    if (drag) {
      if (drag.moved) save();
      drag = null;
      block = false;
      return;
    }
    if (pending && downAt && e.pointerId === downAt.id) {
      // 按住拖曳也能畫：放開的位置當成下一點
      const [x, y] = local(e);
      if (Math.hypot(x - downAt.x, y - downAt.y) > 10) {
        const pt = pointAt(x, y);
        if (pt) {
          pending.points.push(pt);
          if (pending.points.length >= NEED[pending.type]) finish();
        }
      }
      downAt = null;
      redraw();
    }
    if (tool === 'cursor') block = false;
  };
  host.addEventListener('pointerup', up, { capture: true });
  host.addEventListener('pointercancel', () => { drag = null; downAt = null; if (tool === 'cursor') block = false; }, { capture: true });
  host.addEventListener('dblclick', (e) => {
    if (tool !== 'cursor') return;
    const [x, y] = local(e);
    const hit = hitTest(x, y, 7);
    if (hit && (hit.d.type === 'text' || hit.d.type === 'hline' || hit.d.type === 'hray')) editText(hit.d, false);
  });

  document.addEventListener('keydown', (e) => {
    if (/^(INPUT|SELECT|TEXTAREA)$/.test(e.target.tagName)) return;
    if (e.key === 'Escape') {
      if (pending || tool !== 'cursor') { pending = null; hover = null; setTool('cursor'); }
      else if (selected) { selected = null; updateButtons(); }
      redraw();
    } else if ((e.key === 'Delete' || e.key === 'Backspace') && selected) {
      e.preventDefault();
      removeSelected();
    }
  });

  function removeSelected() {
    drawings = drawings.filter((d) => d.id !== selected);
    selected = null;
    save();
    redraw();
  }

  // ---- 工具列 ---------------------------------------------------------------
  const hint = Object.assign(document.createElement('div'), { className: 'draw-hint', hidden: true });
  wrap.append(hint);
  const btns = {};
  const svg = (k) => `<svg viewBox="0 0 24 24" aria-hidden="true">${ICON[k]}</svg>`;
  function button(key, title, onClick) {
    const b = Object.assign(document.createElement('button'), { type: 'button', className: 'dtool', title, innerHTML: svg(key) });
    b.setAttribute('aria-label', title);
    b.addEventListener('click', onClick);
    btns[key] = b;
    bar.append(b);
    return b;
  }
  const sep = () => bar.append(Object.assign(document.createElement('div'), { className: 'sep' }));
  for (const t of TOOLS) {
    if (!t) { sep(); continue; }
    button(t[0], t[1], () => setTool(tool === t[0] ? 'cursor' : t[0]));
  }
  sep();
  button('magnet', '磁吸：點會吸附到 K 棒的開高低收', () => {
    magnet = !magnet;
    layout.magnet = magnet;
    saveLayout();
    updateButtons();
  });
  const colorIn = Object.assign(document.createElement('input'), { type: 'color', className: 'dcolor', title: '顏色（套用到選取的圖形與之後新畫的）' });
  colorIn.addEventListener('input', () => {
    color = colorIn.value;
    const d = drawings.find((x) => x.id === selected);
    if (d) { d.color = color; redraw(); }
  });
  colorIn.addEventListener('change', () => { layout.drawColor = color; saveLayout(); if (selected) save(); });
  bar.append(colorIn);
  const widthIn = Object.assign(document.createElement('select'), { className: 'dwidth', title: '線寬' });
  for (let w = 1; w <= 4; w++) widthIn.append(new Option(String(w), w, false, w === width));
  widthIn.addEventListener('change', () => {
    width = Number(widthIn.value);
    layout.drawWidth = width;
    saveLayout();
    const d = drawings.find((x) => x.id === selected);
    if (d) { d.width = width; save(); redraw(); }
  });
  bar.append(widthIn);
  sep();
  button('del', '刪除選取的圖形（Delete）', removeSelected);
  button('clear', '清除全部繪圖', () => {
    if (!drawings.length || !confirm(`清除全部 ${drawings.length} 個繪圖？`)) return;
    drawings = [];
    selected = null;
    save();
    redraw();
  });

  function setTool(t) {
    tool = t;
    pending = null;
    hover = null;
    block = t !== 'cursor';
    wrap.classList.toggle('drawing', t !== 'cursor');
    hint.hidden = t === 'cursor';
    hint.textContent = (HINT[t] || '') + '・Esc 取消';
    updateButtons();
    redraw();
  }
  function updateButtons() {
    for (const [k, b] of Object.entries(btns)) {
      if (k in NEED || k === 'cursor') b.setAttribute('aria-pressed', String(k === tool));
    }
    btns.magnet.setAttribute('aria-pressed', String(magnet));
    btns.del.disabled = !selected;
    btns.clear.disabled = !drawings.length;
    const d = drawings.find((x) => x.id === selected);
    if (d) {
      colorIn.value = d.color;
      widthIn.value = String(d.width || 1);
    } else {
      colorIn.value = color;
      widthIn.value = String(width);
    }
  }

  // 顯示／隱藏工具列（電腦預設顯示，手機預設收起）
  const isPhone = () => matchMedia('(max-width: 760px)').matches || innerHeight <= 500;
  function showBar(on, remember = true) {
    bar.hidden = !on;
    toggleBtn.setAttribute('aria-pressed', String(on));
    if (!on) setTool('cursor');
    if (remember) { layout.draw = on; saveLayout(); }
  }
  toggleBtn.addEventListener('click', () => showBar(bar.hidden));

  // 換配色時，還沒自己選過顏色就跟著配色的預設繪圖色
  function themeColor() {
    if (!layout.drawColor) color = tx.color('--draw');
    updateButtons();
    redraw();
  }
  tx.onTheme.push(themeColor);
  tx.onReload.push(redraw);

  color = layout.drawColor || tx.color('--draw');
  showBar(layout.draw ?? !isPhone(), false);
  setTool('cursor');
  tx.ready.then((s) => {
    if (!s) return;
    drawings = Array.isArray(s.drawings) ? s.drawings : [];
    updateButtons();
    redraw();
  });
})();
