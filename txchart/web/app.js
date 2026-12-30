/* 看盤前端：K 線＋成交量，SSE 即時更新，可切換商品（預設台指期）。分析圖層等其他程式掛在 window.txchart 上。 */
(() => {
  const LWC = window.LightweightCharts;
  // 配色取自 CSS 變數（style.css 依 data-theme 切換），換配色時重新套用到圖表
  const C = (n) => getComputedStyle(document.documentElement).getPropertyValue(n).trim();
  let UP = C('--up'), DOWN = C('--down');
  // 手機直式畫面窄，預設少顯示一些 K 棒，才看得清楚
  const visibleBars = () => (document.getElementById('chart').clientWidth < 600 ? 70 : 160);

  let tf = 5; // 分 K 為數字，日／週／月 K 為 'D'／'W'／'M'
  const parseTf = (v) => (/^\d+$/.test(String(v)) ? Number(v) : String(v));
  const isPeriod = (t = tf) => typeof t === 'string';
  let prevClose = null; // 上一盤收盤（股票類為今天的參考價），用來算漲跌
  let lastBar = null;

  // ---- 目前商品 ------------------------------------------------------------
  // 代號格式見 instruments.py（F:TXF 台指期、S:2330 台積電…），每台裝置各自記住；viewer 讓程式知道哪個視窗換了商品
  const DEFAULT_SYMBOL = 'F:TXF', SYMBOL_KEY = 'txchart-symbol';
  const TX_SCHEDULE = { day: [31500, 49500], night: [54000, 18000] };
  const viewer = Math.random().toString(36).slice(2) + Date.now().toString(36);
  // 同一個視窗重新載入（或被 Chrome 卸載後回來）前的代號，讓程式知道舊的那個已經不在了
  let previousViewer = '';
  try {
    previousViewer = sessionStorage.getItem('txchart-viewer') || '';
    sessionStorage.setItem('txchart-viewer', viewer);
  } catch (_) {}
  let symbolId = DEFAULT_SYMBOL;
  try { symbolId = localStorage.getItem(SYMBOL_KEY) || DEFAULT_SYMBOL; } catch (_) {}
  let info = { id: symbolId, decimals: 0, schedule: TX_SCHEDULE, depth: true }; // 商品資訊（來自 /api/status）
  const api = (path) => `${path}${path.includes('?') ? '&' : '?'}s=${encodeURIComponent(symbolId)}`;
  const trim = (v, digits) => Number(v.toFixed(digits)); // 去掉浮點誤差

  const WEEK = '日一二三四五六';
  const fmtTime = (t) => {
    const d = new Date(t * 1000);
    const p = (n) => String(n).padStart(2, '0');
    const day = `${d.getUTCFullYear()}/${p(d.getUTCMonth() + 1)}/${p(d.getUTCDate())}`;
    if (tf === 'M') return `${d.getUTCFullYear()}/${p(d.getUTCMonth() + 1)}`;
    if (tf === 'W') return `${day} 週`;
    if (tf === 'D') return `${day}（${WEEK[d.getUTCDay()]}）`;
    return `${day} ${p(d.getUTCHours())}:${p(d.getUTCMinutes())}`;
  };
  const el = document.getElementById('chart');
  const themeOptions = () => ({
    layout: {
      background: { color: C('--bg') }, textColor: C('--muted'),
      panes: { separatorColor: C('--line'), separatorHoverColor: C('--line') },
    },
    grid: { vertLines: { color: C('--grid') }, horzLines: { color: C('--grid') } },
    rightPriceScale: { borderColor: C('--line') },
    timeScale: { borderColor: C('--line') },
    crosshair: { vertLine: { labelBackgroundColor: C('--muted') }, horzLine: { labelBackgroundColor: C('--muted') } },
  });
  const chart = LWC.createChart(el, {
    autoSize: true,
    layout: { fontSize: 12, panes: { enableResize: true }, attributionLogo: false },
    timeScale: { timeVisible: true, secondsVisible: false, rightOffset: 6 },
    crosshair: { mode: LWC.CrosshairMode.Normal },
    localization: { locale: 'zh-TW', timeFormatter: (t) => fmtTime(t) },
  });
  chart.applyOptions(themeOptions());
  const candleColors = () => ({ upColor: UP, downColor: DOWN, wickUpColor: UP, wickDownColor: DOWN });
  const candles = chart.addSeries(LWC.CandlestickSeries, {
    ...candleColors(), borderVisible: false,
    priceFormat: { type: 'price', precision: 0, minMove: 1 },
  });
  const volume = chart.addSeries(LWC.HistogramSeries, {
    priceFormat: { type: 'volume' }, priceLineVisible: false, lastValueVisible: false,
  }, 1);
  chart.panes()[1].setStretchFactor(0.22);

  const volPoint = (b) => ({ time: b.time, value: b.volume, color: (b.close >= b.open ? UP : DOWN) + '99' });

  // ---- 配色 ---------------------------------------------------------------
  const THEMES = ['dark', 'klein', 'light'];
  let theme = document.documentElement.dataset.theme || 'dark';
  function applyTheme(name) {
    if (!THEMES.includes(name)) name = 'dark';
    const changed = name !== theme;
    theme = name;
    document.documentElement.dataset.theme = name;
    try { localStorage.setItem('txchart-theme', name); } catch (_) {}
    document.querySelector('meta[name="theme-color"]')?.setAttribute('content', C('--panel'));
    UP = C('--up'); DOWN = C('--down');
    chart.applyOptions(themeOptions());
    candles.applyOptions(candleColors());
    if (changed && barsByTime.size) volume.setData(window.txchart.bars().map(volPoint));
    window.txchart.onTheme.forEach((fn) => fn(name));
  }

  // ---- 圖例 ---------------------------------------------------------------
  const legend = document.getElementById('legend');
  function showLegend(b) {
    if (!b) { legend.innerHTML = ''; return; }
    const cls = b.close >= b.open ? 'up' : 'down';
    legend.innerHTML = `<b>${fmtTime(b.time)}</b>開 <b>${b.open}</b>高 <b>${b.high}</b>低 <b>${b.low}</b>` +
      `收 <b class="${cls}">${b.close}</b>` +
      (info.kind === 'index' ? `額 <b>${trim(b.volume, 1)} 億</b>` : `量 <b>${trim(b.volume, 3)}</b>`) +
      window.txchart.legendExtras.map((fn) => fn(b.time)).join('');
  }
  const barsByTime = new Map();
  let times = []; // 目前週期 K 棒時間（遞增），給繪圖工具換算座標
  let shownTf = null; // times／圖上 K 棒是哪個週期的（切換週期、資料還沒回來前與 tf 不同）
  let hoverTime = null; // 游標所在的 K；null 表示顯示最新一根
  // 整批換資料時，圖表會在各指標算到一半就通知游標位置，這時候先不更新圖例，全部算完再更新
  let reloading = false;
  const refreshLegend = () => { if (!reloading) showLegend((hoverTime !== null && barsByTime.get(hoverTime)) || lastBar); };
  function setBars(bars, place = () => {}) { // place：放好 K 棒後調整畫面位置
    reloading = true;
    try {
      candles.setData(bars);
      volume.setData(bars.map(volPoint));
      place();
      window.txchart.onReload.forEach((fn) => fn(tf, bars));
    } finally { reloading = false; }
    refreshLegend();
  }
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
    const d = trim(b.close - ref, info.decimals);
    const cls = d > 0 ? 'up' : d < 0 ? 'down' : '';
    lastEl.className = 'price ' + cls;
    chgEl.className = 'chg ' + cls;
    chgEl.textContent = `${d > 0 ? '▲' : d < 0 ? '▼' : ''}${Math.abs(d)}（${(d / ref * 100).toFixed(2)}%）`;
  }

  // 某個時間屬於哪一盤（回傳開盤時間）
  function sessionStart(t) {
    const DAY = 86400, tod = t % DAY, d0 = t - tod, { day, night } = info.schedule;
    if (tod >= day[0] && tod <= day[1]) return d0 + day[0];
    if (night && tod >= night[0]) return d0 + night[0];
    if (night && tod <= night[1]) return d0 - DAY + night[0];
    return t;
  }
  // 上一盤收盤：用 1 分 K 找最後一根所屬那盤之前的那根
  function computePrevClose(bars) {
    if (!bars.length) return null;
    const cur = sessionStart(bars[bars.length - 1].time);
    for (let i = bars.length - 1; i >= 0; i--) {
      if (sessionStart(bars[i].time) !== cur) return bars[i].close;
    }
    return null;
  }

  // ---- 載入與更新 -----------------------------------------------------------
  // 歷史分 K 有兩年（5 分 K 約十萬根），一次只載入最後 PAGE 根；往左拖到接近最左邊時再載入更早的一批
  const PAGE = 3000;
  const PRELOAD = 300; // 畫面左緣離最早一根少於這麼多根時，先載入下一批
  let hasMore = false;
  let loadingOlder = false;
  let loadSeq = 0; // 每次整批載入 +1，載入更早資料途中被整批重載時丟棄結果

  async function load(keepView = false) {
    const ts = chart.timeScale();
    const range = keepView && times.length ? ts.getVisibleLogicalRange() : null;
    // 保持視角：記住畫面左緣是哪根 K、是否貼著最新一根，重載後（根數可能不同）對回同一個位置
    let anchor = null;
    if (range) {
      const i = Math.min(Math.max(Math.floor(range.from), 0), times.length - 1);
      anchor = { time: times[i], frac: range.from - i, width: range.to - range.from,
                 atEnd: range.to >= times.length - 1, fromEnd: times.length - range.from };
    }
    const want = tf;
    const seq = ++loadSeq;
    const limit = keepView ? Math.max(PAGE, times.length) : PAGE; // 已往左載入的部分保留
    const res = await fetch(api(`/api/bars?tf=${tf}&limit=${limit}`));
    if (needLogin(res)) return;
    if (!res.ok) { // 例如同時開太多商品
      showEmpty((await res.json().catch(() => ({}))).error || '載入失敗');
      return;
    }
    const { bars, more } = await res.json();
    if (want !== tf || seq !== loadSeq) return; // 載入途中又切換了週期
    hasMore = !!more;
    chart.applyOptions({ timeScale: { timeVisible: !isPeriod() } });
    barsByTime.clear();
    bars.forEach((b) => barsByTime.set(b.time, b));
    times = bars.map((b) => b.time);
    shownTf = tf;
    lastBar = bars[bars.length - 1] || null;
    showEmpty();
    showQuote(lastBar);
    setBars(bars, () => {
      if (anchor && bars.length) {
        let from;
        if (anchor.atEnd) from = bars.length - anchor.fromEnd;
        else {
          const j = times.findIndex((t) => t >= anchor.time);
          from = (j < 0 ? bars.length - 1 : j) + anchor.frac;
        }
        ts.setVisibleLogicalRange({ from, to: from + anchor.width });
      } else if (bars.length) ts.setVisibleLogicalRange({ from: bars.length - visibleBars(), to: bars.length + 6 });
    });
    maybeLoadOlder();
  }

  // 往左拖：接到更早的 K 棒，畫面停在原來那幾根上
  async function loadOlder() {
    if (!hasMore || loadingOlder || !times.length) return;
    loadingOlder = true;
    const want = tf, seq = loadSeq, first = times[0];
    try {
      const res = await fetch(api(`/api/bars?tf=${tf}&limit=${PAGE}&before=${first}`));
      if (needLogin(res)) return;
      const { bars: older, more } = await res.json();
      if (want !== tf || seq !== loadSeq || times[0] !== first) return;
      hasMore = !!more;
      const add = older.filter((b) => b.time < first && !barsByTime.has(b.time));
      if (!add.length) return;
      const range = chart.timeScale().getVisibleLogicalRange();
      add.forEach((b) => barsByTime.set(b.time, b));
      const all = window.txchart.bars();
      times = all.map((b) => b.time);
      setBars(all, () => {
        if (range) chart.timeScale().setVisibleLogicalRange({ from: range.from + add.length, to: range.to + add.length });
      });
    } catch (_) {
      // 網路暫時失敗：下次拖動再試
    } finally {
      loadingOlder = false;
    }
    maybeLoadOlder();
  }
  function maybeLoadOlder() {
    const r = chart.timeScale().getVisibleLogicalRange();
    if (r && hasMore && r.from < PRELOAD) loadOlder();
  }
  chart.timeScale().subscribeVisibleLogicalRangeChange(maybeLoadOlder);

  async function loadPrevClose() {
    try {
      const want = symbolId;
      const res = await fetch(api('/api/bars?tf=1&limit=3000'));
      const { bars } = await res.json();
      if (want !== symbolId) return;
      prevClose = info.reference ?? computePrevClose(bars);
      showQuote(lastBar);
    } catch (_) {}
  }

  function applyBars(list) {
    for (const b of list) {
      if (b.tf !== tf || shownTf !== tf) continue; // 切換週期中：新週期的資料還沒載入，等整批載入
      if (lastBar && b.time < lastBar.time) {
        // 舊 K 被修正（例如重連回補）：直接整批重載，保持視角
        barsByTime.set(b.time, b);
        scheduleReload();
        continue;
      }
      candles.update(b);
      volume.update(volPoint(b));
      if (!times.length || b.time > times[times.length - 1]) times.push(b.time);
      barsByTime.set(b.time, b);
      lastBar = b;
      emptyEl.hidden = true;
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

  // 沒有 K 棒時顯示原因：載入中、沒有權限、近期沒有成交
  const emptyEl = document.getElementById('empty');
  function showEmpty(text) {
    emptyEl.hidden = barsByTime.size > 0;
    emptyEl.textContent = text || (info.state === 'error' ? info.message : info.state === 'loading' ? '載入中…' : info.note || '尚無資料');
  }

  // ---- 週期切換 -------------------------------------------------------------
  const tfBtns = [...document.querySelectorAll('#tfs button')];
  const markTf = () => tfBtns.forEach((b) => b.setAttribute('aria-selected', String(parseTf(b.dataset.tf) === tf)));
  function selectTf(next, save = true) {
    tf = next;
    if (save) saveSettings({ tf });
    markTf();
    load();
  }
  tfBtns.forEach((b) => b.addEventListener('click', () => selectTf(parseTf(b.dataset.tf))));
  // 設定裡可以隱藏不用的週期按鈕；目前週期被隱藏時，伺服器會改成第一個還顯示的週期
  function showTfs(list, serverTf) {
    const keep = new Set((list || []).map(String));
    tfBtns.forEach((b) => { b.hidden = keep.size > 0 && !keep.has(b.dataset.tf); });
    if (serverTf !== undefined && parseTf(serverTf) !== tf) selectTf(parseTf(serverTf), false);
  }
  document.addEventListener('keydown', (e) => {
    if (e.ctrlKey || e.metaKey || e.altKey || /^(INPUT|SELECT|TEXTAREA)$/.test(e.target.tagName) || document.querySelector('dialog[open]')) return;
    // 數字鍵 1～9 依序切換畫面上顯示的週期
    const shown = tfBtns.filter((b) => !b.hidden);
    const i = Number(e.key) - 1;
    if (i >= 0 && i < shown.length) selectTf(parseTf(shown[i].dataset.tf));
  });

  // ---- 狀態與 SSE -----------------------------------------------------------
  const dot = document.getElementById('dot'), stateEl = document.getElementById('state');
  const STATE = { live: '即時', connecting: '連線中', loading: '載入中', error: '無法載入', demo: '示範模式', off: '與程式斷線' };
  const SESSION = { day: '日盤', night: '夜盤', closed: '休市', demo: '' };
  function showStatus(s) {
    if (s.id && s.id !== symbolId) return; // 切換商品前的舊訊息
    if (s.symbol) {
      document.getElementById('symbol').textContent = s.symbol;
      document.getElementById('symname').textContent = symbolId === DEFAULT_SYMBOL ? '' : s.name || ''; // FITXN*1 不用再寫名稱
      document.getElementById('sym-open').title = '切換商品（按 / 鍵）' + (s.contract ? `，目前近月合約 ${s.contract}` : '');
      document.title = `${s.symbol} ${s.name || ''}・看盤`;
      applyInfo(s);
    }
    dot.className = 'dot ' + (s.state === 'live' ? 'live' : s.state === 'demo' ? 'demo' : ['off', 'error'].includes(s.state) ? 'off' : '');
    const sess = SESSION[s.session] ?? '';
    stateEl.textContent = (STATE[s.state] || s.state) + (sess ? `・${sess}` : '');
  }
  // 套用商品資訊：小數位、交易時段、參考價
  function applyInfo(s) {
    const changed = s.decimals !== info.decimals || JSON.stringify(s.schedule) !== JSON.stringify(info.schedule);
    const moved = s.reference != null && s.reference !== info.reference;
    info = { decimals: 0, schedule: TX_SCHEDULE, depth: true, ...s };
    if (changed) {
      candles.applyOptions({ priceFormat: { type: 'price', precision: info.decimals, minMove: 10 ** -info.decimals } });
      window.txchart.onInfo.forEach((fn) => fn(info));
    }
    if (moved) { prevClose = info.reference; showQuote(lastBar); }
    if (!barsByTime.size) showEmpty();
  }

  // 切換商品。成功時先呼叫 onSwitched 再載入 K 棒、回傳 null；失敗回傳錯誤訊息（留在原商品）
  async function selectSymbol(id, onSwitched = () => {}) {
    if (id === symbolId) { onSwitched(); return null; }
    if (es) { es.close(); es = null; } // 先停掉，免得自動重連又把舊商品接回來
    let s = null, error = null;
    try {
      const res = await openSymbol(id);
      if (needLogin(res)) return null;
      s = await res.json();
      if (!res.ok) error = s.error || '無法切換';
    } catch (_) { error = '與程式斷線，無法切換'; }
    if (error) { connect(); return error; }
    onSwitched();
    symbolId = id;
    try { localStorage.setItem(SYMBOL_KEY, id); } catch (_) {}
    // 清掉舊商品的畫面
    loadSeq++;
    barsByTime.clear();
    times = [];
    shownTf = null;
    lastBar = prevClose = hoverTime = null;
    hasMore = false;
    lastEl.textContent = '—';
    lastEl.className = 'price';
    chgEl.textContent = '';
    showStatus(s);
    showEmpty();
    setBars([]);
    window.txchart.onSymbol.forEach((fn) => fn(id, info));
    connect();
    await load();
    loadPrevClose();
    return null;
  }
  const openSymbol = (id) => fetch('/api/open', {
    method: 'POST', headers: { 'Content-Type': 'application/json' }, body: JSON.stringify({ s: id, c: viewer }),
  });

  setInterval(() => {
    const d = new Date(Date.now() + 8 * 3600e3);
    document.getElementById('clock').textContent = d.toISOString().slice(11, 19);
  }, 1000);

  let connectedOnce = false;
  let es = null;
  function connect() {
    if (es) es.close();
    const cur = es = new EventSource(api(`/api/stream?c=${viewer}&p=${previousViewer}`));
    window.txchart.stream = es;
    if (window.txchart.onStream) window.txchart.onStream(es); // 五檔／成交明細
    es.addEventListener('open', () => {
      // 重新連線後補齊；剛切換的商品可能在推送接上之前就載入完了，圖還是空的也再抓一次
      if (connectedOnce || !barsByTime.size) { load(true); loadPrevClose(); }
      connectedOnce = true;
    });
    es.addEventListener('bars', (e) => applyBars(JSON.parse(e.data)));
    es.addEventListener('reset', (e) => {
      // 只有部分週期重算（日週月 K、或歷史分 K 下載完成）時，其他週期的畫面不必重載
      const only = JSON.parse(e.data || '{}').tfs;
      if (only && !only.includes(tf)) return;
      load(!!only); // 歷史資料到了：畫面停在原處，只是往左多了更早的 K 棒
      if (!only) loadPrevClose();
    });
    es.addEventListener('status', (e) => showStatus(JSON.parse(e.data)));
    es.addEventListener('error', () => {
      showStatus({ state: 'off' });
      // 一般斷線瀏覽器會自己重連；被判定為永久失敗（CLOSED）時不會，要自己來，視窗在背景時也一樣
      if (cur.readyState === EventSource.CLOSED) setTimeout(() => { if (es === cur) connect(); }, 3000);
      // 網頁版：可能是登入過期（401），檢查一下，需要就回登入頁
      fetch(api('/api/status')).then(needLogin).catch(() => {});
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
  // Chrome 凍結過這個視窗：期間的推送可能丟了一部分，重新接上並補齊
  document.addEventListener('resume', () => connect());
  // 視窗真的關掉時通知程式。沒有通知的斷線（凍結、卸載）程式會當成視窗還在背景，不結束
  window.addEventListener('pagehide', () => {
    navigator.sendBeacon('/api/bye', new Blob([JSON.stringify({ c: viewer })], { type: 'application/json' }));
  });
  // 雲端免費主機一段時間沒有請求會休眠；畫面開著時每 4 分鐘問一下狀態，讓它保持醒著
  setInterval(() => {
    if (document.visibilityState === 'visible') fetch(api('/api/status')).then(needLogin).catch(() => {});
  }, 4 * 60e3);

  // 設定存在程式端的 settings.json，所有視窗共用、重開沿用。
  // 另外在瀏覽器記一份：雲端主機重啟後設定檔會消失，用這份補回去。
  const LOCAL_KEY = 'txchart-settings';
  function remember(s) {
    if (!s || !s.params) return;
    const { fresh, ...keep } = s;
    try { localStorage.setItem(LOCAL_KEY, JSON.stringify(keep)); } catch (_) {}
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
    onBars: [], onReload: [], legendExtras: [], saveSettings, remember, ready, showTfs, refreshLegend,
    onTheme: [], applyTheme, color: C, get theme() { return theme; },
    get chartTimes() { return times; }, // 目前週期所有 K 棒時間（遞增）
    get chartTf() { return shownTf; }, // chartTimes 是哪個週期的
    barAt: (t) => barsByTime.get(t),
    // 商品：api() 替網址加上目前商品；onSymbol 切換商品後、onInfo 小數位或交易時段改變後呼叫
    api, selectSymbol, onSymbol: [], onInfo: [], DEFAULT_SYMBOL,
    get symbolId() { return symbolId; }, get info() { return info; },
    get digits() { return Math.max(1, info.decimals); }, // 均線等計算值顯示到小數幾位
  };

  (async () => {
    let s = null;
    try { s = await loadSettings(); } catch (_) {}
    settingsReady(s);
    if (s) tf = parseTf(s.tf || 5);
    if (s) showTfs(s.tfs);
    if (s) applyTheme(s.theme);
    markTf();
    if (symbolId !== DEFAULT_SYMBOL) {
      // 上次看的商品打不開（例如同時開太多）就回到台指期
      let ok = false;
      try {
        const res = await openSymbol(symbolId);
        ok = res.ok;
        if (ok) showStatus(await res.json());
      } catch (_) {}
      if (!ok) symbolId = DEFAULT_SYMBOL;
    }
    window.txchart.onSymbol.forEach((fn) => fn(symbolId, info));
    await load();
    loadPrevClose();
    connect();
  })();
})();
