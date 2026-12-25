/* 手動繪圖：趨勢線、射線、延伸線、水平線、水平射線、垂直線、平行通道、矩形、斐波那契回撤、文字。
   看盤程式（window.txchart）與歷史模擬交易（txreplay/web/chart.js）共用；tx 是圖表與存檔的接口。
   歷史模擬交易另外有斐波那契延伸、風報比、量測（tx.drawExtra）。
   點用（K 棒時間, 價格）記錄，所有週期共用，存在設定裡（重開、換裝置都在）。
   操作：選工具後在圖上點起點、終點（也可以按住拖曳）；游標模式下點圖形可選取、拖曳移動或拉端點，
   Delete 刪除選取、Esc 取消。手機一樣用點的：點一下選取，再按住圖形或端點拖曳；點兩下編輯文字。 */
function initDrawing(tx) {
  const { chart, candles } = tx;
  const wrap = document.getElementById('chart-wrap');
  const host = document.getElementById('chart');
  const bar = document.getElementById('drawbar');
  const toggleBtn = document.getElementById('draw-toggle');

  // ---- 工具定義 -------------------------------------------------------------
  const NEED = { trend: 2, ray: 2, xline: 2, hline: 1, hray: 1, vline: 1, channel: 3, rect: 2, fib: 2, text: 1, fibext: 3, rr: 3, measure: 2 };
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
    fibext: '<path d="M11 4h10M11 9h10M11 14h10"/><path d="M3 20l4-9 3 6 4-8" stroke-dasharray="2 2"/>',
    rr: '<path d="M4 13h16M4 4h16v16H4z"/><path d="M12 11V6.5M10 8.5l2-2 2 2"/>',
    measure: '<path d="M3 16L16 3l5 5L8 21z"/><path d="M7 12l2 2M10 9l3 3M13 6l2 2"/>',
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
    ...(tx.drawExtra ? [null, ['fibext', '斐波那契延伸'], ['rr', '風報比（進場、停損、停利）'], ['measure', '量測（點數、漲跌幅、根數、時間）']] : []),
  ];
  const HINT = {
    trend: '點起點、再點終點（或按住拖曳）', ray: '點起點、再點方向', xline: '點兩點決定直線',
    hline: '點一下放水平線', hray: '點一下放水平射線', vline: '點一下放垂直線',
    channel: '點兩點畫中軸線，第三點決定通道寬度', rect: '點兩個對角', fib: '點起點（波段起點）、再點終點',
    text: '點一下放文字', fibext: '點波段起點、波段終點，再點回檔的位置', rr: '點進場價，再點停損、停利',
    measure: '點起點、再點終點（或按住拖曳）',
  };
  const FIB = [0, 0.236, 0.382, 0.5, 0.618, 0.786, 1];
  const FIBEXT = [0, 0.382, 0.618, 1, 1.272, 1.618, 2, 2.618];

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
  let lastPointer = 'mouse'; // 最近一次是滑鼠還是手指（手指時端點畫大一點）

  let saved = {}; // 商品代號 → 繪圖：每個商品各自一份

  const layout = tx.layout || {};
  const saveLayout = tx.saveLayout || (() => {});
  magnet = !!layout.magnet;
  width = layout.drawWidth || 1;

  // ---- 座標換算（時間 ↔ 邏輯索引 ↔ 像素） ------------------------------------
  // 圖形的點存「時間＋價格」，所有週期共用；每次繪製時換算成目前週期的邏輯索引（K 棒序號，可帶小數）。
  // 規則（換週期時圖形才會停在同一個位置）：
  // - 分 K：落在哪根 K 就是那根，小數部分＝在那根 K 內經過的比例（5 分 K 畫的點在 60 分 K 上也不會跳到整點）。
  // - 日週月 K：先換成交易日（夜盤歸下一個營業日，與日 K 相同），在 K 棒內依盤中時間左右偏移；
  //   在日週月 K 上點的點記成該 K 棒那天 08:45（日盤開盤），切到分 K 就落在開盤那根。
  // - 比已載入的 K 棒更早：向程式查詢實際落在第幾根（只載入最近幾千根，不能用固定間隔推算）。
  // - 最新一根之後（未來）：依交易時段（日盤 08:45–13:45、夜盤 15:00–05:00、跳過週末）推算之後的 K 棒時間。
  const ts = chart.timeScale();
  const DAY = 86400;
  let DAY_OPEN, DAY_CLOSE, NIGHT_OPEN, NIGHT_CLOSE, NIGHT_LEN; // 目前商品的交易時段（預設台指期）
  function useSchedule({ day, night }) {
    [DAY_OPEN, DAY_CLOSE] = day;
    [NIGHT_OPEN, NIGHT_CLOSE] = night || [Infinity, -1]; // 沒有夜盤：任何時間都不算夜盤
    NIGHT_LEN = DAY - NIGHT_OPEN + NIGHT_CLOSE;
  }
  useSchedule(tx.info.schedule);
  const dow = (t) => (Math.floor(t / DAY) + 4) % 7; // 0＝週日（圖表時間是「台北時間當 UTC」的秒數）
  const isWeekday = (d) => { const w = dow(d); return w >= 1 && w <= 5; };
  const nextWeekday = (d) => { while (!isWeekday(d)) d += DAY; return d; };
  const curTf = () => tx.chartTf ?? tx.tf;
  const isPeriod = (tf = curTf()) => typeof tf === 'string';

  // 某個時間屬於哪個交易日（當天 00:00），以及在那個交易日裡的位置 q（-0.45 夜盤開盤 … 0 日盤開盤 … 0.45 日盤收盤）
  function tradingDay(t) {
    const tod = ((t % DAY) + DAY) % DAY, d0 = t - tod, wd = dow(d0);
    const night = (el) => -0.45 + (0.4 * el) / NIGHT_LEN;
    if (tod >= NIGHT_OPEN) {
      return isWeekday(d0) ? { day: nextWeekday(d0 + DAY), q: night(tod - NIGHT_OPEN) } : { day: nextWeekday(d0), q: -0.45 };
    }
    if (tod < NIGHT_CLOSE) {
      return wd >= 2 && wd <= 6 ? { day: nextWeekday(d0), q: night(tod + DAY - NIGHT_OPEN) } : { day: nextWeekday(d0), q: -0.45 };
    }
    if (!isWeekday(d0)) return { day: nextWeekday(d0), q: -0.45 };
    if (tod < DAY_OPEN) return { day: d0, q: -0.05 };
    return { day: d0, q: (0.45 * Math.min(tod - DAY_OPEN, DAY_CLOSE - DAY_OPEN)) / (DAY_CLOSE - DAY_OPEN) };
  }
  // 用來找 K 棒的鍵：分 K 是時間本身，日週月 K 是交易日
  const keyOf = (t, tf = curTf()) => (isPeriod(tf) ? tradingDay(t).day : t);

  // 時間在「時間為 bt 的那根 K」裡的偏移（0＝K 棒中央）
  function within(t, bt, tf = curTf()) {
    if (!isPeriod(tf)) return Math.min(Math.max((t - bt) / (Number(tf) * 60), 0), 1);
    if (t === bt || t === bt + DAY_OPEN) return 0; // 在這根日週月 K 上點的點（含舊版存的 00:00）
    const { day, q } = tradingDay(t);
    const days = (day - bt) / DAY;
    if (tf === 'D') return days === 0 ? q : 0.5;
    if (tf === 'W') return days < 7 ? (days + q) * 0.18 : 0.5;
    return days < 31 ? ((days + q) / 31) * 0.9 : 0.5;
  }

  // 下一根 K 的時間（未來的 K 棒用）：分 K 依交易時段、日 K 跳過週末、週 K +7 天、月 K 下個月 1 日
  function sessionEnd(t) {
    const tod = ((t % DAY) + DAY) % DAY, d0 = t - tod, wd = dow(d0);
    if (tod >= DAY_OPEN && tod < DAY_CLOSE && isWeekday(d0)) return d0 + DAY_CLOSE;
    if (tod >= NIGHT_OPEN && isWeekday(d0)) return d0 + DAY + NIGHT_CLOSE;
    if (tod < NIGHT_CLOSE && wd >= 2 && wd <= 6) return d0 + NIGHT_CLOSE;
    return null;
  }
  function nextOpen(t) {
    const d0 = t - (((t % DAY) + DAY) % DAY);
    for (let d = d0; ; d += DAY) {
      if (!isWeekday(d)) continue;
      if (d + DAY_OPEN > t) return d + DAY_OPEN;
      if (NIGHT_OPEN < DAY && d + NIGHT_OPEN > t) return d + NIGHT_OPEN;
    }
  }
  function nextBar(t, tf) {
    if (tf === 'D') return nextWeekday(t + DAY);
    if (tf === 'W') return t + 7 * DAY;
    if (tf === 'M') { const d = new Date(t * 1000); return Date.UTC(d.getUTCFullYear(), d.getUTCMonth() + 1, 1) / 1000; }
    const end = sessionEnd(t), n = t + Number(tf) * 60;
    return end !== null && n < end ? n : nextOpen(end ?? t);
  }
  let fut = { tf: null, from: null, times: [] }; // fut.times[0] 是最後一根已有的 K
  function futureTimes(tf, last, until, count) {
    if (fut.tf !== tf || fut.from !== last) fut = { tf, from: last, times: [last] };
    const a = fut.times;
    while (a.length < 50000 && (until !== undefined ? a[a.length - 1] <= until : a.length <= count)) a.push(nextBar(a[a.length - 1], tf));
    return a;
  }

  // 比已載入更早的點：向程式查實際位置（查到前先用平均間隔估計）
  let past = { tf: null, ref: null, map: new Map(), asking: new Set() };
  let askTimer = null;
  function askPast(key) {
    past.asking.add(key);
    if (askTimer) return;
    askTimer = setTimeout(async () => {
      askTimer = null;
      const { tf, ref } = past, keys = [...past.asking].filter((k) => !past.map.has(k)).slice(0, 2000);
      past.asking.clear();
      if (!keys.length) return;
      keys.forEach((k) => past.map.set(k, undefined)); // 查詢中，不重複問
      try {
        const pos = tx.barPos ? tx.barPos(keys) : (await (await fetch(tx.api(`/api/bar_pos?tf=${tf}&ref=${ref}&t=${keys.join(',')}`))).json()).pos;
        if (past.tf !== tf || past.ref !== ref) return;
        keys.forEach((k, i) => past.map.set(k, pos?.[i] ?? null));
        redraw();
      } catch (_) {
        keys.forEach((k) => past.map.delete(k)); // 之後重畫時再問
      }
    }, 30);
  }

  // 時間 → { l: 邏輯索引, i: 所在那根 K 的序號 }
  function locate(t) {
    const a = tx.chartTimes, n = a.length, tf = curTf();
    if (!n || t === null || t === undefined) return null;
    const key = keyOf(t, tf);
    if (key < a[0]) {
      if (past.tf !== tf || past.ref !== a[0]) past = { tf, ref: a[0], map: new Map(), asking: new Set() };
      const hit = past.map.get(key);
      if (hit) {
        const [off, bt] = hit;
        return { i: off, l: off + within(t, bt, tf), bt };
      }
      if (hit === undefined && !past.map.has(key)) askPast(key);
      // 估計：已載入 K 棒的平均間隔（含收盤、週末的空檔）
      const gap = n > 1 ? (a[n - 1] - a[0]) / (n - 1) : DAY;
      const l = (key - a[0]) / gap;
      return { i: Math.floor(l), l, bt: null };
    }
    let lo, bt;
    if (key >= a[n - 1]) {
      const f = futureTimes(tf, a[n - 1], key);
      let j = f.length - 1;
      while (j > 0 && f[j] > key) j--;
      lo = n - 1 + j; bt = f[j];
    } else {
      let l0 = 0, hi = n - 1;
      while (hi - l0 > 1) { const m = (l0 + hi) >> 1; if (a[m] <= key) l0 = m; else hi = m; }
      lo = l0; bt = a[lo];
    }
    return { i: lo, l: lo + within(t, bt, tf), bt };
  }
  const timeToLogical = (t) => locate(t)?.l ?? null;
  // 第 i 根 K 的時間（可以是未來或更早，更早的部分用平均間隔估計）
  function barTime(i) {
    const a = tx.chartTimes, n = a.length;
    if (!n) return null;
    if (i >= 0 && i < n) return a[i];
    if (i >= n) return futureTimes(curTf(), a[n - 1], undefined, i - n + 1)[i - n + 1] ?? null;
    const gap = n > 1 ? (a[n - 1] - a[0]) / (n - 1) : DAY;
    return Math.round(a[0] + i * gap);
  }
  // 在圖上點的位置記成哪個時間：分 K＝那根 K 的時間，日週月 K＝那天 08:45
  function logicalToTime(l) {
    const t = barTime(Math.round(l));
    return t === null ? null : isPeriod() ? t + DAY_OPEN : t;
  }
  // 整個圖形左右移動 dl 根：每個點跟著所在那根 K 平移，K 棒內的偏移不變（不會吸到整點）
  function shiftTime(t, dl) {
    if (!dl) return t;
    const loc = locate(t);
    if (!loc) return t;
    const from = barTime(loc.i), to = barTime(loc.i + dl);
    return from === null || to === null ? t : t + (to - from);
  }
  // 邏輯索引 → 像素。圖表的 logicalToCoordinate 只吃整數（帶小數會回傳 0，圖形就被甩到最左邊），
  // 小數部分自己在相鄰兩根之間內插
  function lx(l) {
    const i = Math.floor(l), f = l - i;
    const x0 = ts.logicalToCoordinate(i);
    if (x0 === null || !f) return x0;
    const x1 = ts.logicalToCoordinate(i + 1);
    return x1 === null ? x0 : x0 + f * (x1 - x0);
  }
  const X = (t) => { const l = timeToLogical(t); return l === null ? null : lx(l); };
  const Y = (p) => candles.priceToCoordinate(p);
  const snap = (p) => Number(p.toFixed(tx.info.decimals)); // 價格對齊商品的小數位
  function pointAt(x, y) {
    const l = ts.coordinateToLogical(x);
    let p = candles.coordinateToPrice(y);
    if (l === null || p === null) return null;
    const t = logicalToTime(l);
    if (t === null) return null;
    if (magnet) {
      const b = tx.barAt(barTime(Math.round(l)));
      if (b) p = [b.open, b.high, b.low, b.close].reduce((m, v) => (Math.abs(v - p) < Math.abs(m - p) ? v : m));
    }
    return { t, p: snap(p) };
  }

  // ---- 繪製 -----------------------------------------------------------------
  const contrast = (hex) => {
    const n = parseInt(hex.slice(1), 16);
    return ((n >> 16) * 299 + ((n >> 8) & 255) * 587 + (n & 255) * 114) / 1000 > 150 ? '#000000' : '#ffffff';
  };
  const alpha = (hex, a) => hex + Math.round(a * 255).toString(16).padStart(2, '0');
  const fmtP = (p) => Number(p).toLocaleString('en-US', { maximumFractionDigits: tx.digits });
  const signed = (v) => (v > 0 ? '+' : v < 0 ? '−' : '') + fmtP(Math.abs(v));
  function duration(sec) {
    const m = Math.round(sec / 60), d = Math.floor(m / 1440), h = Math.floor((m % 1440) / 60);
    return [d && `${d} 天`, h && `${h} 小時`, (m % 60 || !m) && `${m % 60} 分`].filter(Boolean).join(' ');
  }
  const FONT = '12px "Microsoft JhengHei", "PingFang TC", sans-serif';

  // 兩點連線延伸到畫布邊緣（ray 只往第二點方向延伸）
  function extend(x1, y1, x2, y2, W, H, both) {
    const dx = x2 - x1, dy = y2 - y1;
    if (!dx && !dy) return [[x1, y1], [x2, y2]];
    const far = (W + H) * 4 / Math.hypot(dx, dy);
    const a = both ? [x1 - dx * far, y1 - dy * far] : [x1, y1];
    return [a, [x1 + dx * far, y1 + dy * far]];
  }

  // 一個圖形的幾何：線段（給繪製與點選）、填色區、文字、端點。線段、填色區、文字可以帶 color 蓋過圖形顏色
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
      case 'fibext': {
        g.dashed.push([a, b]);
        if (!c) break;
        g.dashed.push([b, c]);
        const [p1, p2, p3] = d.points.map((pt) => pt.p), x2 = c[0] + Math.max(120, Math.abs(b[0] - a[0]));
        for (const lv of FIBEXT) {
          const price = p3 + (p2 - p1) * lv, y = Y(price);
          if (y === null) continue;
          g.segs.push([[c[0], y], [x2, y]]);
          g.labels.push({ text: `${lv} (${fmtP(price)})`, x: c[0] + 4, y: y - 8, small: true });
        }
        break;
      }
      case 'rr': {
        const [entry, stop, target] = d.points.map((pt) => pt.p), up = tx.color('--up'), down = tx.color('--down');
        const xs = P.map((q) => q[0]), x1 = Math.min(...xs), x2 = Math.max(...xs, x1 + 90);
        const side = Math.sign(entry - stop); // 停損在下面＝做多
        const zone = (y, col, title, price, sign) => {
          g.fills.push(Object.assign([[x1, a[1]], [x2, a[1]], [x2, y], [x1, y]], { color: col }));
          g.segs.push(Object.assign([[x1, y], [x2, y]], { color: col }));
          const pts = Math.abs(price - entry), money = tx.pointValue ? tx.pointValue(pts) : '';
          g.labels.push({ text: `${title} ${fmtP(price)}（${sign}${fmtP(pts)} 點${money && `，${money}`}）`, x: x1 + 4, y: y + (y > a[1] ? 13 : -13), box: true, keep: true, color: col });
        };
        g.segs.push([[x1, a[1]], [x2, a[1]]]);
        zone(b[1], down, '停損', stop, '−');
        if (!c) break;
        const good = side && Math.sign(target - entry) === side;
        if (good) zone(c[1], up, '停利', target, '+');
        else g.dashed.push([[x1, c[1]], [x2, c[1]]]);
        g.labels.push({ text: good ? `${side > 0 ? '做多' : '做空'} ${fmtP(entry)}・風報比 1：${(Math.abs(target - entry) / Math.abs(entry - stop)).toFixed(2)}` : '停損、停利要在進場價的兩側', x: x1 + 4, y: a[1], box: true, keep: true });
        break;
      }
      case 'measure': {
        const [p1, p2] = d.points.map((pt) => pt.p), col = tx.color(p2 >= p1 ? '--up' : '--down');
        const r = [[a[0], a[1]], [b[0], a[1]], [b[0], b[1]], [a[0], b[1]]];
        g.fills.push(Object.assign(r, { color: col }));
        [[r[0], r[1]], [r[1], r[2]], [r[2], r[3]], [r[3], r[0]]].forEach((s) => g.segs.push(Object.assign(s, { color: col })));
        g.dashed.push([a, b]);
        const [t1, t2] = d.points.map((pt) => pt.t), bars = Math.abs(locate(t2).i - locate(t1).i);
        g.labels.push({ text: `${signed(p2 - p1)} 點（${signed(((p2 - p1) / p1) * 100)}%）・${bars} 根・${duration(Math.abs(t2 - t1))}`, x: Math.min(a[0], b[0]), y: b[1] + (p2 >= p1 ? -14 : 14), box: true, keep: true, color: col });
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
      ctx.fillStyle = alpha(poly.color || col, d.type === 'fib' ? 0.06 : 0.14);
      ctx.beginPath();
      poly.forEach(([x, y], i) => (i ? ctx.lineTo(x, y) : ctx.moveTo(x, y)));
      ctx.closePath();
      ctx.fill();
    }
    for (const seg of g.segs) {
      const [p, q] = seg;
      ctx.strokeStyle = seg.color || col;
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
        const x = l.keep ? Math.max(4, Math.min(l.x, W - w - 6)) : l.x; // keep：靠近右邊時往左移，整行都看得到
        ctx.fillRect(x - 3, l.y - 10, w + 6, 20);
        ctx.fillStyle = l.color || col;
        ctx.fillText(l.text, x, l.y);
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
        ctx.arc(x, y, lastPointer === 'touch' ? 7 : 4.5, 0, Math.PI * 2);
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
        const i = g.handles.findIndex(([hx, hy]) => Math.hypot(hx - x, hy - y) <= tol + (tol > 10 ? 8 : 3));
        if (i >= 0) return { d, handle: i };
      }
    }
    // 先找線（線在矩形、通道裡面時點得到線），再找填色區
    for (let k = drawings.length - 1; k >= 0; k--) {
      const g = geometry(drawings[k], W, H);
      if (g && g.segs.some(([p, q]) => segDist(x, y, p, q) <= tol)) return { d: drawings[k] };
    }
    for (let k = drawings.length - 1; k >= 0; k--) {
      const d = drawings[k];
      const g = geometry(d, W, H);
      if (!g) continue;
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
  let unsaved = null;
  function save() {
    updateButtons();
    if (tx.saveDrawings) { tx.saveDrawings(drawings); return; }
    const id = tx.symbolId;
    saved[id] = drawings;
    unsaved = id === tx.DEFAULT_SYMBOL ? { drawings } : { symbol_drawings: { [id]: drawings } };
    clearTimeout(saveTimer);
    saveTimer = setTimeout(flush, 500);
  }
  function flush() {
    clearTimeout(saveTimer);
    if (unsaved) tx.saveSettings(unsaved);
    unsaved = null;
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
  // 手指比滑鼠粗：點選範圍、端點、開始拖曳的距離都放大
  const TOL = { mouse: 7, touch: 20 };
  const MOVE = { mouse: 3, touch: 8 };
  const kind = (e) => (e.pointerType === 'touch' || e.pointerType === 'pen' ? 'touch' : 'mouse');
  const local = (e) => {
    const r = host.getBoundingClientRect();
    return [e.clientX - r.left, e.clientY - r.top];
  };
  const inPlot = (x, y) => x >= 0 && y >= 0 && x <= ts.width() && y <= chart.panes()[0].getHeight();

  // 圖表的平移、縮放是聽 mousedown／touchstart／touchmove；畫圖或拖曳圖形時在外層攔下來。
  // 手機上還要取消觸控的預設動作：不然瀏覽器會把這次滑動當成捲動頁面，送出 pointercancel，拖到一半就斷掉。
  host.addEventListener('mousedown', (e) => { if (block) e.stopPropagation(); }, { capture: true });
  host.addEventListener('touchstart', (e) => {
    // 有些瀏覽器（iOS）touchstart 比 pointerdown 早到：這裡先判斷這一下是不是要畫圖／拖圖形
    if (!block && e.touches.length === 1) {
      const [x, y] = local(e.touches[0]);
      if (inPlot(x, y) && (tool !== 'cursor' || hitTest(x, y, TOL.touch))) block = true;
    }
    if (block) { e.stopPropagation(); if (e.cancelable) e.preventDefault(); }
  }, { capture: true, passive: false });
  host.addEventListener('touchmove', (e) => {
    if (block) { e.stopPropagation(); if (e.cancelable) e.preventDefault(); }
  }, { capture: true, passive: false });
  host.addEventListener('touchend', (e) => {
    if (block) e.stopPropagation();
    if (!e.touches.length && !drag && tool === 'cursor') block = false;
  }, { capture: true });

  let downAt = null;
  let lastTap = null; // 手機點兩下編輯文字
  host.addEventListener('pointerdown', (e) => {
    if (e.button > 0 || !e.isPrimary) return; // 第二根手指（雙指縮放）不當成畫圖的點
    lastPointer = kind(e);
    const [x, y] = local(e);
    if (!inPlot(x, y)) return; // 價格軸、成交量區：交給圖表
    if (tool !== 'cursor') {
      block = true;
      const pt = pointAt(x, y);
      if (!pt) return;
      if (!pending) pending = { type: tool, points: [] };
      pending.points.push(pt);
      hover = pt;
      downAt = { x, y, id: e.pointerId };
      host.setPointerCapture(e.pointerId);
      if (pending.points.length >= NEED[pending.type]) {
        finish();
        block = true; // 畫完會切回游標，但這一下還是不要傳給圖表（放開時才解除）
      }
      redraw();
      return;
    }
    const hit = hitTest(x, y, TOL[lastPointer]);
    if (!hit) {
      block = false;
      if (selected) { selected = null; updateButtons(); redraw(); }
      return;
    }
    block = true;
    selected = hit.d.id;
    updateButtons();
    drag = {
      d: hit.d, handle: hit.handle, moved: false, x, y, id: e.pointerId, min: MOVE[lastPointer],
      orig: hit.d.points.map((p) => ({ ...p })),
      startL: ts.coordinateToLogical(x), startP: candles.coordinateToPrice(y),
    };
    host.setPointerCapture(e.pointerId);
    redraw();
  }, { capture: true });

  host.addEventListener('pointermove', (e) => {
    const [x, y] = local(e);
    if (drag) {
      if (e.pointerId !== drag.id) return;
      if (!drag.moved && Math.hypot(x - drag.x, y - drag.y) < drag.min) return;
      drag.moved = true;
      const d = drag.d;
      if (drag.handle !== undefined) {
        const pt = pointAt(x, y);
        if (pt) d.points[drag.handle] = pt;
      } else {
        const l = ts.coordinateToLogical(x), p = candles.coordinateToPrice(y);
        if (l === null || p === null || drag.startL === null || drag.startP === null) return;
        // 以整根 K 為單位左右移動，每個點在自己那根 K 內的位置不變；只上下移動時時間完全不動
        const dl = Math.round(l - drag.startL), dp = p - drag.startP;
        d.points = drag.orig.map((o) => ({ t: shiftTime(o.t, dl), p: snap(o.p + dp) }));
      }
      redraw();
      return;
    }
    if (pending) {
      if (downAt && e.pointerId !== downAt.id) return;
      hover = pointAt(x, y);
      redraw();
      return;
    }
    if (tool === 'cursor' && e.pointerType === 'mouse') {
      wrap.classList.toggle('over-drawing', !!hitTest(x, y, TOL.mouse));
    }
  }, { capture: true });

  function endDrag() {
    if (drag.moved) save();
    drag = null;
    block = false;
  }
  const up = (e) => {
    if (drag) {
      if (e.pointerId !== drag.id) return;
      const tap = !drag.moved, d = drag.d;
      endDrag();
      // 手機沒有雙擊：同一個文字／水平線 400ms 內點兩下就編輯文字
      if (tap && e.pointerType !== 'mouse') {
        const now = Date.now();
        if (lastTap && lastTap.id === d.id && now - lastTap.at < 400 && /^(text|hline|hray)$/.test(d.type)) {
          lastTap = null;
          editText(d, false);
        } else lastTap = { id: d.id, at: now };
      }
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
  host.addEventListener('pointercancel', (e) => {
    // 被系統中斷（來電、手勢）：已經拖過的位置照樣存起來，不會停在一半又沒存
    if (drag && e.pointerId === drag.id) endDrag();
    if (downAt && e.pointerId === downAt.id) downAt = null;
    if (tool === 'cursor') block = false;
  }, { capture: true });
  host.addEventListener('dblclick', (e) => {
    if (tool !== 'cursor') return;
    const [x, y] = local(e);
    const hit = hitTest(x, y, TOL.mouse);
    if (hit && (hit.d.type === 'text' || hit.d.type === 'hline' || hit.d.type === 'hray')) editText(hit.d, false);
  });

  document.addEventListener('keydown', (e) => {
    if (/^(INPUT|SELECT|TEXTAREA)$/.test(e.target.tagName) || document.querySelector('dialog[open]')) return;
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
  // 給除錯／測試看目前的圖形與換算結果
  tx.drawing = { list: () => drawings, x: X, y: Y, logical: timeToLogical, hit: (x, y, tol) => hitTest(x, y, tol), get selected() { return selected; }, get tool() { return tool; } };
  tx.onReload.push(redraw);
  // 切換商品：先存好舊商品的圖形，再換成新商品自己的
  tx.onInfo.push((info) => { useSchedule(info.schedule); fut = { tf: null, from: null, times: [] }; });
  tx.onSymbol.push((id) => {
    flush();
    past = { tf: null, ref: null, map: new Map(), asking: new Set() };
    drawings = (tx.loadDrawings ? tx.loadDrawings() : saved[id]) || [];
    selected = drag = null;
    setTool('cursor');
  });

  color = layout.drawColor || tx.color('--draw');
  showBar(layout.draw ?? !isPhone(), false);
  setTool('cursor');
  tx.ready.then((s) => {
    if (!s) return;
    saved = { ...(s.symbol_drawings || {}), [tx.DEFAULT_SYMBOL]: Array.isArray(s.drawings) ? s.drawings : [] };
    drawings = saved[tx.symbolId] || [];
    updateButtons();
    redraw();
  });
}
if (window.txchart) initDrawing(window.txchart);
