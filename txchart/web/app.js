/* 台指期看盤前端：K 線＋成交量，SSE 即時更新。步驟三的分析圖層會掛在 window.txchart 上。 */
(() => {
  const LWC = window.LightweightCharts;
  const css = getComputedStyle(document.documentElement);
  const C = (n) => css.getPropertyValue(n).trim();
  const UP = C('--up'), DOWN = C('--down');
  // 手機直式畫面窄，預設少顯示一些 K 棒，才看得清楚
  const visibleBars = () => (document.getElementById('chart').clientWidth < 600 ? 70 : 160);

  let tf = 5;
  let prevClose = null; // 上一盤收盤，用來算漲跌
  let lastBar = null;

  const fmtTime = (t) => {
    const d = new Date(t * 1000);
    const p = (n) => String(n).padStart(2, '0');
    return `${d.getUTCFullYear()}/${p(d.getUTCMonth() + 1)}/${p(d.getUTCDate())} ${p(d.getUTCHours())}:${p(d.getUTCMinutes())}`;
  };
  const el = document.getElementById('chart');
  const chart = LWC.createChart(el, {
    autoSize: true,
    layout: {
      background: { color: C('--bg') }, textColor: C('--muted'), fontSize: 12,
      panes: { separatorColor: C('--line'), separatorHoverColor: C('--line'), enableResize: true },
      attributionLogo: false,
    },
    grid: { vertLines: { color: '#1a2029' }, horzLines: { color: '#1a2029' } },
    rightPriceScale: { borderColor: C('--line') },
    timeScale: { borderColor: C('--line'), timeVisible: true, secondsVisible: false, rightOffset: 6 },
    crosshair: { mode: LWC.CrosshairMode.Normal },
    localization: { locale: 'zh-TW', timeFormatter: (t) => fmtTime(t) },
  });
  const candles = chart.addSeries(LWC.CandlestickSeries, {
    upColor: UP, downColor: DOWN, wickUpColor: UP, wickDownColor: DOWN, borderVisible: false,
    priceFormat: { type: 'price', precision: 0, minMove: 1 },
  });
  const volume = chart.addSeries(LWC.HistogramSeries, {
    priceFormat: { type: 'volume' }, priceLineVisible: false, lastValueVisible: false,
  }, 1);
  chart.panes()[1].setStretchFactor(0.22);

  const volPoint = (b) => ({ time: b.time, value: b.volume, color: (b.close >= b.open ? UP : DOWN) + '99' });

  // ---- 圖例 ---------------------------------------------------------------
  const legend = document.getElementById('legend');
  function showLegend(b) {
    if (!b) { legend.innerHTML = ''; return; }
    const cls = b.close >= b.open ? 'up' : 'down';
    legend.innerHTML = `<b>${fmtTime(b.time)}</b>開 <b>${b.open}</b>高 <b>${b.high}</b>低 <b>${b.low}</b>` +
      `收 <b class="${cls}">${b.close}</b>量 <b>${b.volume}</b>`;
  }
  const barsByTime = new Map();
  let hoverTime = null; // 游標所在的 K；null 表示顯示最新一根
  const refreshLegend = () => showLegend((hoverTime !== null && barsByTime.get(hoverTime)) || lastBar);
  chart.subscribeCrosshairMove((p) => {
    hoverTime = p && p.time !== undefined ? p.time : null;
    refreshLegend();
  });

  // ---- 頂部報價 -------------------------------------------------------------
  const lastEl = document.getElementById('last'), chgEl = document.getElementById('chg');
  function showQuote(b) {
    if (!b) return;
    lastEl.textContent = b.close;
    const ref = prevClose ?? b.open;
    const d = b.close - ref;
    const cls = d > 0 ? 'up' : d < 0 ? 'down' : '';
    lastEl.className = 'price ' + cls;
    chgEl.className = 'chg ' + cls;
    chgEl.textContent = `${d > 0 ? '▲' : d < 0 ? '▼' : ''}${Math.abs(d)}（${(d / ref * 100).toFixed(2)}%）`;
  }

  // 上一盤收盤：用 1 分 K 找最後一根之前、時間差超過 60 分鐘的那根（換盤的缺口）
  function computePrevClose(bars) {
    for (let i = bars.length - 1; i > 0; i--) {
      if (bars[i].time - bars[i - 1].time > 3600) return bars[i - 1].close;
    }
    return null;
  }

  // ---- 載入與更新 -----------------------------------------------------------
  async function load(keepView = false) {
    const range = keepView ? chart.timeScale().getVisibleLogicalRange() : null;
    const res = await fetch(`/api/bars?tf=${tf}`);
    if (needLogin(res)) return;
    const { bars } = await res.json();
    barsByTime.clear();
    bars.forEach((b) => barsByTime.set(b.time, b));
    candles.setData(bars);
    volume.setData(bars.map(volPoint));
    lastBar = bars[bars.length - 1] || null;
    document.getElementById('empty').hidden = bars.length > 0;
    if (range) chart.timeScale().setVisibleLogicalRange(range);
    else if (bars.length) chart.timeScale().setVisibleLogicalRange({ from: bars.length - visibleBars(), to: bars.length + 6 });
    showLegend(lastBar);
    showQuote(lastBar);
    window.txchart.onReload.forEach((fn) => fn(tf, bars));
  }

  async function loadPrevClose() {
    try {
      const res = await fetch('/api/bars?tf=1');
      prevClose = computePrevClose((await res.json()).bars);
      showQuote(lastBar);
    } catch (_) {}
  }

  function applyBars(list) {
    for (const b of list) {
      if (b.tf !== tf) continue;
      if (lastBar && b.time < lastBar.time) {
        // 舊 K 被修正（例如重連回補）：直接整批重載，保持視角
        barsByTime.set(b.time, b);
        scheduleReload();
        continue;
      }
      candles.update(b);
      volume.update(volPoint(b));
      barsByTime.set(b.time, b);
      lastBar = b;
      document.getElementById('empty').hidden = true;
    }
    showQuote(lastBar);
    refreshLegend();
    window.txchart.onBars.forEach((fn) => fn(tf, list.filter((b) => b.tf === tf)));
  }
  let reloadTimer = null;
  function scheduleReload() {
    clearTimeout(reloadTimer);
    reloadTimer = setTimeout(() => load(true), 300);
  }

  // ---- 週期切換 -------------------------------------------------------------
  const tfBtns = [...document.querySelectorAll('#tfs button')];
  function selectTf(next) {
    tf = next;
    saveSettings({ tf });
    tfBtns.forEach((b) => b.setAttribute('aria-selected', String(Number(b.dataset.tf) === tf)));
    load();
  }
  tfBtns.forEach((b) => b.addEventListener('click', () => selectTf(Number(b.dataset.tf))));
  document.addEventListener('keydown', (e) => {
    const map = { '1': 1, '2': 5, '3': 10, '4': 60 };
    if (map[e.key] && !e.ctrlKey && !e.metaKey && !e.altKey) selectTf(map[e.key]);
  });

  // ---- 狀態與 SSE -----------------------------------------------------------
  const dot = document.getElementById('dot'), stateEl = document.getElementById('state');
  const STATE = { live: '即時', connecting: '連線中', demo: '示範模式', off: '與程式斷線' };
  const SESSION = { day: '日盤', night: '夜盤', closed: '休市', demo: '' };
  function showStatus(s) {
    if (s.symbol) document.getElementById('symbol').textContent = s.symbol;
    dot.className = 'dot ' + (s.state === 'live' ? 'live' : s.state === 'demo' ? 'demo' : s.state === 'off' ? 'off' : '');
    const sess = SESSION[s.session] ?? '';
    stateEl.textContent = (STATE[s.state] || s.state) + (sess ? `・${sess}` : '');
  }
  setInterval(() => {
    const d = new Date(Date.now() + 8 * 3600e3);
    document.getElementById('clock').textContent = d.toISOString().slice(11, 19);
  }, 1000);

  let connectedOnce = false;
  let es = null;
  function connect() {
    if (es) es.close();
    es = new EventSource('/api/stream');
    es.addEventListener('open', () => { if (connectedOnce) load(true); connectedOnce = true; });
    es.addEventListener('bars', (e) => applyBars(JSON.parse(e.data)));
    es.addEventListener('reset', () => { load(); loadPrevClose(); });
    es.addEventListener('status', (e) => showStatus(JSON.parse(e.data)));
    es.addEventListener('error', () => {
      showStatus({ state: 'off' });
      // 網頁版：可能是登入過期（401），檢查一下，需要就回登入頁
      fetch('/api/status').then(needLogin).catch(() => {});
    });
  }

  // 網頁版登入過期時回登入頁（桌面版不會發生）
  function needLogin(res) {
    if (res.status !== 401) return false;
    location.href = '/login';
    return true;
  }

  // 手機切到背景時連線會被系統切斷；回到前景就重新連線並補齊 K 棒
  document.addEventListener('visibilitychange', () => {
    if (document.visibilityState !== 'visible') return;
    if (!es || es.readyState === EventSource.CLOSED) connect();
    load(true);
  });
  // 雲端免費主機一段時間沒有請求會休眠；畫面開著時每 4 分鐘問一下狀態，讓它保持醒著
  setInterval(() => {
    if (document.visibilityState === 'visible') fetch('/api/status').then(needLogin).catch(() => {});
  }, 4 * 60e3);

  // 設定存在程式端的 settings.json，所有視窗共用、重開沿用。
  // 另外在瀏覽器記一份：雲端主機重啟後設定檔會消失，用這份補回去。
  const LOCAL_KEY = 'txchart-settings';
  function remember(s) {
    if (!s || !s.params) return;
    try { localStorage.setItem(LOCAL_KEY, JSON.stringify({ tf: s.tf, enabled: s.enabled, params: s.params })); } catch (_) {}
  }
  async function saveSettings(patch) {
    try {
      const res = await fetch('/api/settings', {
        method: 'POST', headers: { 'Content-Type': 'application/json' }, body: JSON.stringify(patch),
      });
      const s = await res.json();
      remember(s);
      return s;
    } catch (_) { return null; }
  }
  async function loadSettings() {
    const res = await fetch('/api/settings');
    if (needLogin(res)) return null;
    let s = await res.json();
    if (s.fresh) {
      let saved = null;
      try { saved = JSON.parse(localStorage.getItem(LOCAL_KEY) || 'null'); } catch (_) {}
      if (saved) s = (await saveSettings(saved)) || s;
    } else {
      remember(s);
    }
    return s;
  }
  let settingsReady;
  const ready = new Promise((r) => { settingsReady = r; });

  // 給分析圖層使用
  window.txchart = {
    chart, candles, volume, LWC,
    get tf() { return tf; },
    bars: () => [...barsByTime.values()].sort((a, b) => a.time - b.time),
    onBars: [], onReload: [], saveSettings, remember, ready,
  };

  (async () => {
    let s = null;
    try { s = await loadSettings(); } catch (_) {}
    settingsReady(s);
    if (s) tf = s.tf || 5;
    tfBtns.forEach((b) => b.setAttribute('aria-selected', String(Number(b.dataset.tf) === tf)));
    await load();
    loadPrevClose();
    connect();
  })();
})();
