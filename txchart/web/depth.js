/* 右側欄：最佳五檔＋成交明細（富果 books／trades 即時推送），欄寬與上下高度可拖曳調整。
   版面大小記在這台裝置的瀏覽器裡（手機和電腦螢幕不同，各自記）。 */
(() => {
  const tx = window.txchart;
  const root = document.documentElement;
  const side = document.getElementById('side');
  const splitSide = document.getElementById('split-side');
  const splitBook = document.getElementById('split-book');
  const toggleBtn = document.getElementById('side-toggle');
  const bookRows = document.getElementById('book-rows');
  const bookSum = document.getElementById('book-sum');
  const bookTime = document.getElementById('book-time');
  const tapeRows = document.getElementById('tape-rows');
  const tapeCount = document.getElementById('tape-count');
  const MAX_ROWS = 100;
  const isPhone = () => matchMedia('(max-width: 760px)').matches;

  // ---- 版面（記在瀏覽器） -------------------------------------------------
  const LAYOUT_KEY = 'txchart-layout';
  let layout = {};
  try { layout = JSON.parse(localStorage.getItem(LAYOUT_KEY) || '{}') || {}; } catch (_) {}
  const saveLayout = () => { try { localStorage.setItem(LAYOUT_KEY, JSON.stringify(layout)); } catch (_) {} };
  tx.layout = layout;
  tx.saveLayout = saveLayout;

  const clamp = (v, lo, hi) => Math.min(Math.max(v, lo), hi);
  function applySizes() {
    const main = document.getElementById('main');
    if (layout.sideW) side.style.setProperty('--side-w', clamp(layout.sideW, 200, Math.max(220, main.clientWidth - 260)) + 'px');
    if (layout.bookH) side.style.setProperty('--book-h', clamp(layout.bookH, 120, Math.max(140, side.clientHeight - 100)) + 'px');
    if (layout.sideH) side.style.setProperty('--side-h', clamp(layout.sideH, 120, Math.max(140, main.clientHeight - 160)) + 'px');
  }
  // 預設：電腦顯示；手機（直式、橫放）先收起來，把空間留給 K 線
  const defaultShown = () => !isPhone() && innerHeight > 500;
  function setShown(on, remember = true) {
    side.hidden = !on;
    splitSide.hidden = !on;
    toggleBtn.setAttribute('aria-pressed', String(on));
    if (remember) { layout.side = on; saveLayout(); }
    if (on) { applySizes(); render(); }
  }
  toggleBtn.addEventListener('click', () => setShown(side.hidden));

  // 拖曳分隔線：滑鼠與手指都用 pointer 事件
  function dragger(handle, onMove) {
    handle.addEventListener('pointerdown', (e) => {
      e.preventDefault();
      handle.setPointerCapture(e.pointerId);
      handle.classList.add('dragging');
      const move = (ev) => onMove(ev);
      const up = () => {
        handle.classList.remove('dragging');
        handle.removeEventListener('pointermove', move);
        handle.removeEventListener('pointerup', up);
        handle.removeEventListener('pointercancel', up);
        saveLayout();
      };
      handle.addEventListener('pointermove', move);
      handle.addEventListener('pointerup', up);
      handle.addEventListener('pointercancel', up);
    });
  }
  dragger(splitSide, (e) => {
    const r = document.getElementById('main').getBoundingClientRect();
    if (isPhone()) layout.sideH = Math.round(r.bottom - e.clientY);
    else layout.sideW = Math.round(r.right - e.clientX);
    applySizes();
  });
  dragger(splitBook, (e) => {
    layout.bookH = Math.round(e.clientY - side.getBoundingClientRect().top);
    applySizes();
  });
  addEventListener('resize', applySizes);

  // ---- 資料 ---------------------------------------------------------------
  let book = null;
  let trades = []; // 新的在前

  const fmt = (v) => (v == null ? '' : Number(v).toLocaleString('en-US', { maximumFractionDigits: 3 }));

  function renderBook() {
    if (side.hidden) return;
    if (!tx.info.depth) {
      bookRows.innerHTML = '<div class="empty-note">指數沒有最佳五檔</div>';
      bookSum.innerHTML = '';
      bookTime.textContent = '';
      return;
    }
    if (!book || (!book.bids.length && !book.asks.length)) {
      bookRows.innerHTML = '<div class="empty-note">等待五檔資料…</div>';
      bookSum.innerHTML = '';
      bookTime.textContent = '';
      return;
    }
    const max = Math.max(1, ...book.bids.map((x) => x[1]), ...book.asks.map((x) => x[1]));
    let html = '';
    for (let i = 0; i < 5; i++) {
      const b = book.bids[i], a = book.asks[i];
      const wb = b ? (b[1] / max) * 50 : 0, wa = a ? (a[1] / max) * 50 : 0;
      html += `<div class="book-row"><i class="bar-b" style="width:${wb}%"></i><i class="bar-a" style="width:${wa}%"></i>` +
        `<span class="bq">${b ? fmt(b[1]) : ''}</span><span class="bp">${b ? fmt(b[0]) : ''}</span>` +
        `<span class="ap">${a ? fmt(a[0]) : ''}</span><span class="aq">${a ? fmt(a[1]) : ''}</span></div>`;
    }
    bookRows.innerHTML = html;
    const sb = book.bids.reduce((s, x) => s + x[1], 0), sa = book.asks.reduce((s, x) => s + x[1], 0);
    const pb = sb + sa ? (sb / (sb + sa)) * 100 : 50;
    bookSum.innerHTML = `<span>委買 <b>${fmt(sb)}</b></span><span>${pb.toFixed(0)}%</span><span class="r">委賣 <b>${fmt(sa)}</b></span>` +
      `<div class="ratio"><i style="width:${pb}%;background:var(--up)"></i><i style="flex:1;background:var(--down)"></i></div>`;
    bookTime.innerHTML = (book.trial ? '<span class="trial">試撮</span>' : '') + book.t;
  }

  const sideClass = (s) => (s > 0 ? 'up' : s < 0 ? 'down' : '');
  const rowHtml = (r, flash) =>
    `<div class="tape-row${r.q >= 20 ? ' big' : ''}${flash ? ' flash' : ''}"><span class="t">${r.t}</span>` +
    `<span class="${sideClass(r.s)}">${fmt(r.p)}</span><span class="${sideClass(r.s)}">${fmt(r.q)}</span></div>`;

  function renderTape(fresh = 0) {
    if (side.hidden) return;
    if (!trades.length) {
      tapeRows.innerHTML = `<div class="empty-note">${tx.info.depth ? '等待成交資料…' : '指數沒有成交明細'}</div>`;
      tapeCount.textContent = '';
      return;
    }
    tapeRows.innerHTML = trades.map((r, i) => rowHtml(r, i < fresh)).join('');
    tapeCount.textContent = `最近 ${trades.length} 筆`;
  }
  function render() { renderBook(); renderTape(); }

  async function load() {
    try {
      const want = tx.symbolId;
      const res = await fetch(tx.api('/api/depth'));
      if (!res.ok || want !== tx.symbolId) return;
      const d = await res.json();
      book = d.book;
      trades = (d.trades || []).slice(0, MAX_ROWS);
      render();
    } catch (_) {}
  }

  // 主程式的 SSE 連線上多掛幾個事件
  let frame = 0;
  tx.onStream = (es) => {
    es.addEventListener('book', (e) => {
      book = JSON.parse(e.data);
      cancelAnimationFrame(frame);
      frame = requestAnimationFrame(renderBook);
    });
    es.addEventListener('trades', (e) => {
      const list = JSON.parse(e.data); // 舊→新
      trades = list.reverse().concat(trades).slice(0, MAX_ROWS);
      renderTape(Math.min(list.length, 10));
    });
    es.addEventListener('tape', load);
    es.addEventListener('open', load); // 重新連線後補齊
  };
  if (tx.stream) tx.onStream(tx.stream);
  tx.onSymbol.push(() => { book = null; trades = []; render(); });

  setShown(layout.side ?? defaultShown(), false);
  load();
})();
