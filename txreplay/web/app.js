/* 歷史模擬交易主程式：載入資料、開始／接續模擬、播放控制、設定與存檔。 */
(() => {
  const $ = (id) => document.getElementById(id);
  const T = TXCORE;
  // 每秒走幾秒行情
  const SPEEDS = [[20, '20 秒'], [60, '1 分鐘'], [120, '2 分鐘'], [300, '5 分鐘'], [600, '10 分鐘'], [1200, '20 分鐘'], [1800, '30 分鐘'], [3600, '1 小時'], [7200, '2 小時'], [18000, '5 小時']];
  const PREFS = {
    theme: 'dark', tf: 5, speed: 1, night: true, mode: 'flash', product: 'TX', ladder: 5, pauseFill: true, pauseOpen: false, desk: 205, cfg: {}, draw: {},
    ma: [[5, '#f5c242', true], [10, '#4fc3f7', false], [20, '#e040fb', true], [60, '#ff9800', true], [120, '#8bc34a', false], [240, '#9e9e9e', false]].map(([period, color, on]) => ({ period, color, on, width: 1 })),
    supertrend: { on: true, period: 10, mult: 3, rma: true, signals: true, highlight: true, width: 2, up_color: '#ef5350', dn_color: '#26a69a' },
    mcginley: { on: true, period: 14, color: '#2979ff', width: 2 },
  };

  const host = window.replayHost || null; // 手機 App 提供的功能（android/web/bridge.js）；電腦版沒有

  const app = window.replay = {
    prefs: structuredClone(PREFS), engine: null, meta: null, playing: false,
    money: (v) => Math.round(v).toLocaleString('en-US'),
    price: (v) => Number(v).toLocaleString('en-US', { maximumFractionDigits: 1 }),
    pnl(v, tag = 'span', unit = '') { return `<${tag} class="${v > 0 ? 'up' : v < 0 ? 'down' : ''}">${v > 0 ? '+' : ''}${(v || 0).toLocaleString('en-US', { maximumFractionDigits: 2 })}${unit}</${tag}>`; }, // v || 0：不要出現 −0

    // ---- 時間顯示（隱藏日期時只顯示第幾天） ----
    day(sec) {
      const d = Math.floor(sec / 86400) - Math.floor(this.engine.startT / 1440) + 1;
      return d > 0 ? `第 ${d} 天` : `前 ${1 - d} 天`;
    },
    time(sec, tf = null) {
      const d = new Date(sec * 1000), p = (n) => String(n).padStart(2, '0'), clock = `${p(d.getUTCHours())}:${p(d.getUTCMinutes())}`;
      const date = this.meta && this.meta.blind ? this.day(sec) : `${d.getUTCFullYear()}/${p(d.getUTCMonth() + 1)}/${p(d.getUTCDate())}`;
      return tf === 'D' ? date + (this.meta && this.meta.blind ? '' : `（${'日一二三四五六'[d.getUTCDay()]}）`) : `${date} ${clock}`;
    },
    tickMark(sec, type) { // type：0 年、1 月、2 日、3 時間；沒有隱藏日期時用圖表預設
      if (!this.meta || !this.meta.blind) return null;
      return type <= 2 ? this.day(sec).replace(/\s/g, '') : this.time(sec).slice(-5);
    },
    sessionRange() { // 這一盤到目前的高低
      const e = this.engine, { h, l } = e.mkt;
      if (this._rangeFor !== e.session) { this._rangeFor = e.session; this._range = { high: -Infinity, low: Infinity, next: e.session.a }; }
      const r = this._range;
      for (; r.next < e.i; r.next++) { r.high = Math.max(r.high, h[r.next]); r.low = Math.min(r.low, l[r.next]); }
      const p = e.mkt.path(e.i).slice(0, e.k + 1);
      return { high: Math.max(r.high, ...p), low: Math.min(r.low, ...p) };
    },

    toast(text, bad = false) {
      const el = Object.assign(document.createElement('div'), { className: `toast${bad ? ' bad' : ''}`, textContent: text });
      $('toasts').append(el);
      while ($('toasts').children.length > 5) $('toasts').firstChild.remove();
      setTimeout(() => el.remove(), 5000);
    },
    // 執行一個帳戶操作：錯誤顯示在下單匣，成功就更新畫面
    act(fn) {
      $('msg').textContent = '';
      if (this.meta.review) { this.toast('正在看匯入的明細，不能下單；要下單請按「換一場」', true); return false; }
      try { fn(); this.engine.broker.mark(); } catch (err) {
        if (!(err instanceof T.OrderError)) throw err;
        $('msg').textContent = err.message;
        this.toast(err.message, true);
        return false;
      } finally { this.drain(); this.chart.lines(); this.show(true); }
      this.dirty = true;
      return true;
    },
    pause() { if (this.playing) setPlaying(false); },
    market: () => marketFor(false),
    range: () => `${isoDay(data.cols.t[0])}～${isoDay(data.cols.t[data.info.count - 1])}`,
    // 開啟匯入的明細：存成獨立的一筆，原本的模擬先存檔；同一份匯入過就接著用（畫過的線還在）
    async openReview(id, review) {
      if (busy) return;
      await this.save();
      const saved = (await get('/api/sessions').catch(() => [])).some((s) => s.id === id) ? await get(`/api/sessions/${id}`).catch(() => null) : null;
      const mkt = marketFor(false);
      setTf(10);
      if (saved && saved.meta && saved.meta.review) { start(new T.Engine(mkt, saved.cfg, 0, saved), { ...saved.meta, review }); return; }
      start(new T.Engine(mkt, { ...this.prefs.cfg, dayOnly: false }, TradeReview.end(review, mkt)), { id, name: '', blind: false, review });
    },
    pickPrice(price) { this.desk.setPrice(price); },
    // 取走撮合的通知；回傳要不要暫停
    drain() {
      const { broker } = this.engine;
      let stop = false, filled = false;
      for (const ev of broker.events) {
        if (ev.type === 'open') { if (this.prefs.pauseOpen) { stop = true; this.toast(ev.text); } continue; }
        filled = filled || ev.type === 'fill';
        this.toast(ev.text, ['reject', 'call', 'liquidation'].includes(ev.type));
        if (ev.type === 'fill' ? this.prefs.pauseFill : ['call', 'liquidation', 'settle'].includes(ev.type)) stop = true;
      }
      if (broker.events.length) this.dirty = true;
      broker.events = [];
      if (filled) this.chart.marks();
      return stop;
    },

    // ---- 顯示 ----
    show(force = false) {
      const e = this.engine, a = e.broker.account(), s = e.broker.s;
      const base = e.mkt.prevClose(e.i), diff = base === null ? 0 : e.price - base, cls = diff > 0 ? 'up' : diff < 0 ? 'down' : '';
      $('last').textContent = e.price.toLocaleString('en-US'); $('last').className = `last ${cls}`;
      $('chg').textContent = base === null ? '' : `${diff > 0 ? '▲' : diff < 0 ? '▼' : ''}${Math.abs(diff)}（${((diff / base) * 100).toFixed(2)}%）`; $('chg').className = cls;
      $('clock').textContent = this.time(e.seconds);
      $('sess').textContent = `${e.session.night ? '夜盤' : '日盤'}${e.mkt.span(e.i) === 5 ? '・5 分 K 資料' : ''}`;
      $('a-equity').textContent = this.money(a.equity);
      $('a-today').innerHTML = this.pnl(Math.round(a.equity - s.today.start));
      $('a-float').innerHTML = this.pnl(a.unrealized);
      $('a-avail').textContent = this.money(a.available);
      $('a-margin').textContent = `${this.money(a.used)}／${this.money(a.maint)}`;
      $('a-risk').textContent = a.risk === null ? '—' : `${a.risk.toFixed(0)}%`;
      $('a-risk').className = a.risk !== null && a.equity < a.maint ? 'up' : '';
      $('a-roi').innerHTML = this.pnl(Math.round(((a.equity - e.cfg.capital) / e.cfg.capital) * 10000) / 100, 'span', '%');
      $('track').style.width = `${((e.i - this.startIndex) / Math.max(1, e.mkt.n - 1 - this.startIndex)) * 100}%`;
      this.desk.refresh(force);
    },

    savePrefs() {
      clearTimeout(this._prefTimer);
      this._prefTimer = setTimeout(() => post('/api/prefs', this.prefs), 400);
    },
    async save() {
      if (!this.engine || !this.dirty) return;
      this.dirty = false;
      const a = this.engine.broker.account(), { broker } = this.engine;
      const summary = {
        name: this.meta.name, blind: this.meta.blind, saved: new Date().toISOString(), from: this.engine.startT, to: this.engine.minute, dayOnly: this.engine.cfg.dayOnly,
        capital: broker.cfg.capital, equity: Math.round(a.equity), trades: broker.s.trades.length,
      };
      const { review } = this.meta;
      if (review) {
        const all = [...review.trades, ...review.opens];
        summary.review = { file: review.file, count: all.length, gross: review.gross, net: review.trades.reduce((n, t) => n + t.net, 0), from: Math.min(...all.map((x) => x.t0)) / 60, to: Math.max(...all.map((x) => x.t1 ?? x.t0)) / 60 };
      }
      const ok = await post(`/api/sessions/${this.meta.id}`, { summary, meta: this.meta, ...this.engine.save() });
      if (!ok) { this.dirty = true; this.toast('存檔失敗，請確認模擬程式還開著', true); }
    },
  };

  async function post(url, data) {
    try { return (await fetch(url, { method: 'POST', headers: { 'Content-Type': 'application/json' }, body: JSON.stringify(data) })).ok; } catch (_) { return false; }
  }
  async function load(url) { // 連線瞬間被拒絕（程式正忙）就再試幾次；有回應但不是 200 不重試
    for (let left = 6; ; left--) {
      let r;
      try { r = await fetch(url); } catch (err) {
        if (!left) throw err;
        await new Promise((done) => { setTimeout(done, 500); });
        continue;
      }
      if (!r.ok) throw new Error(`${url} ${r.status}`);
      return r;
    }
  }
  const get = async (url) => (await load(url)).json();

  // ---- 播放 -------------------------------------------------------------------
  let lastFrame = 0, budget = 0, lastShow = 0, busy = false;
  const span = () => app.engine.mkt.span(app.engine.i) * (60 / T.STEPS); // 一步代表幾秒行情
  function setPlaying(on) {
    if (on && app.engine.ended) { app.toast('已經播到資料的最後一天'); on = false; }
    app.playing = on;
    $('play').textContent = on ? '⏸ 暫停' : '▶ 播放';
    if (host) host.playing(on); // 播放中不要關螢幕
    if (on) { lastFrame = performance.now(); budget = 0; requestAnimationFrame(frame); } else if (app.engine) { app.show(); app.save(); }
  }
  function frame(now) {
    if (!app.playing) return;
    budget += (Math.min(now - lastFrame, 100) / 1000) * SPEEDS[app.prefs.speed][0];
    lastFrame = now;
    const until = performance.now() + 30;
    let moved = false, stop = false;
    while (budget >= span() && !stop && performance.now() < until) {
      budget -= span();
      if (!app.engine.step()) { stop = true; app.toast('已經播到資料的最後一天'); break; }
      moved = true;
      if (app.engine.broker.events.length) stop = app.drain();
    }
    if (budget > span() * 400) budget = 0; // 電腦跟不上時不要累積
    if (moved) {
      app.dirty = true;
      app.chart.tick();
      if (now - lastShow > 90 || stop) { lastShow = now; app.show(); }
    }
    if (stop) setPlaying(false); else requestAnimationFrame(frame);
  }
  // 一次走到 done() 成立；中途有需要暫停的事件就停下來
  async function run(done) {
    if (busy || !app.engine) return;
    setPlaying(false);
    busy = true;
    let alive = true;
    while (alive) {
      const until = performance.now() + 40;
      while (alive && performance.now() < until) {
        if (!app.engine.step()) { app.toast('已經播到資料的最後一天'); alive = false; } else if ((app.engine.broker.events.length && app.drain()) || done(app.engine)) alive = false;
      }
      app.chart.tick(); app.show();
      if (alive) await new Promise(requestAnimationFrame);
    }
    busy = false;
    app.dirty = true;
    app.save();
  }
  function nextBar() {
    const s = app.chart.series;
    run((e) => e.k === T.STEPS - 1 && (e.i + 1 >= e.mkt.n || (s.key(e.i) !== null && s.key(e.i + 1) !== s.key(e.i))));
  }
  function nextSession() { const now = app.engine.session; run((e) => e.session !== now); }
  function goTo() {
    const target = Date.parse($('goto').value + 'Z') / 60000;
    if (!Number.isFinite(target)) return;
    if (target <= app.engine.minute) { app.toast('只能往後快轉；要從更早開始請開新模擬', true); return; }
    run((e) => e.minute >= target);
  }
  $('play').addEventListener('click', () => { if (!busy) setPlaying(!app.playing); });
  $('next-bar').addEventListener('click', nextBar);
  $('next-sess').addEventListener('click', nextSession);
  $('goto-btn').addEventListener('click', goTo);
  $('speed').max = SPEEDS.length - 1;
  function setSpeed(v) {
    app.prefs.speed = Math.min(SPEEDS.length - 1, Math.max(0, v));
    $('speed').value = app.prefs.speed;
    $('speed-text').textContent = `1 秒走 ${SPEEDS[app.prefs.speed][1]}`;
    app.savePrefs();
  }
  $('speed').addEventListener('input', () => setSpeed(Number($('speed').value)));
  $('pause-fill').addEventListener('change', (e) => { app.prefs.pauseFill = e.target.checked; app.savePrefs(); });
  $('pause-open').addEventListener('change', (e) => { app.prefs.pauseOpen = e.target.checked; app.savePrefs(); });
  document.addEventListener('keydown', (e) => {
    if (!app.engine || e.ctrlKey || e.metaKey || e.altKey || document.querySelector('dialog[open]') || /^(INPUT|SELECT|TEXTAREA)$/.test(e.target.tagName) && e.target.type !== 'range' && e.target.type !== 'checkbox') return;
    const run1 = { ' ': () => { if (!busy) setPlaying(!app.playing); }, ArrowRight: nextBar, '+': () => setSpeed(app.prefs.speed + 1), '=': () => setSpeed(app.prefs.speed + 1), '-': () => setSpeed(app.prefs.speed - 1) }[e.key];
    const tab = /^[1-5]$/.test(e.key) ? $('tfs').children[Number(e.key) - 1] : null;
    if (!run1 && !tab) return;
    e.preventDefault();
    if (document.activeElement && document.activeElement !== document.body) document.activeElement.blur(); // 空白鍵不要又按到剛點過的按鈕
    if (tab) tab.click(); else run1();
  });

  // ---- 週期與指標 ---------------------------------------------------------------
  function setTf(tf) {
    app.prefs.tf = tf;
    [...$('tfs').children].forEach((b) => b.setAttribute('aria-pressed', String(b.dataset.tf === String(tf))));
    app.savePrefs();
    if (app.engine) app.chart.open(tf);
  }
  $('tfs').addEventListener('click', (e) => { const v = e.target.dataset.tf; if (v) setTf(v === 'D' ? 'D' : Number(v)); });
  function changed() { app.savePrefs(); chips(); if (app.engine) app.chart.restyle(); }
  function chips() {
    const { ma, supertrend: st, mcginley: mg } = app.prefs;
    const items = [...ma.map((m) => [m, `MA${m.period}`, m.color]), [st, 'Supertrend', st.up_color], [mg, 'McGinley', mg.color]];
    $('ind-chips').replaceChildren(...items.map(([cfg, name, color]) => {
      const b = Object.assign(document.createElement('button'), { type: 'button', textContent: name });
      b.setAttribute('aria-pressed', String(cfg.on)); b.style.setProperty('--c', color);
      b.addEventListener('click', () => { cfg.on = !cfg.on; changed(); });
      return b;
    }));
  }
  function indicatorForm() {
    const form = $('ind-form'), { prefs } = app, el = (tag, props = {}, ...kids) => { const x = Object.assign(document.createElement(tag), props); x.append(...kids); return x; };
    const check = (cfg, key, text) => { const i = el('input', { type: 'checkbox', checked: cfg[key] }); i.addEventListener('change', () => { cfg[key] = i.checked; changed(); }); return el('label', {}, i, text); };
    const color = (cfg, key, text) => { const i = el('input', { type: 'color', value: cfg[key] }); i.addEventListener('change', () => { cfg[key] = i.value; changed(); }); return el('label', {}, text, i); };
    const width = (cfg) => { const s = el('select', {}, ...[1, 2, 3, 4].map((w) => el('option', { value: w, textContent: `${w}px`, selected: w === cfg.width }))); s.addEventListener('change', () => { cfg.width = Number(s.value); changed(); }); return el('label', {}, '粗細', s); };
    const number = (cfg, key, text, min, max, step = 1) => {
      const i = el('input', { type: 'number', min, max, step, value: cfg[key], required: true });
      i.addEventListener('change', () => { if (i.checkValidity()) { cfg[key] = Number(i.value); changed(); } });
      return el('label', {}, text, i, el('span', { className: 'muted', textContent: `${min}～${max}` }));
    };
    const line = (...kids) => el('div', { className: 'line' }, ...kids);
    const box = (title, ...kids) => el('fieldset', {}, el('legend', { textContent: title }), ...kids);
    const { supertrend: st, mcginley: mg } = prefs;
    const themes = el('select', {}, ...[['dark', '深色'], ['klein', '克萊茵藍＋黃'], ['light', '淺色']].map(([v, t]) => el('option', { value: v, textContent: t, selected: v === prefs.theme })));
    themes.addEventListener('change', () => { prefs.theme = themes.value; applyTheme(); app.savePrefs(); });
    const night = el('input', { type: 'checkbox', checked: prefs.night });
    night.addEventListener('change', () => { prefs.night = night.checked; app.savePrefs(); if (app.engine) app.chart.open(prefs.tf); });
    form.replaceChildren(
      box('均線（簡單移動平均）', ...prefs.ma.map((m) => line(el('span', { className: 'name' }, check(m, 'on', `MA${m.period}`)), color(m, 'color', '顏色'), width(m)))),
      box('Supertrend', line(check(st, 'on', '顯示'), check(st, 'signals', 'Buy／Sell 標記'), check(st, 'highlight', '趨勢底色')),
        line(number(st, 'period', 'ATR 週期', 1, 100), number(st, 'mult', 'ATR 倍數', 0.5, 10, 0.1)),
        line(check(st, 'rma', 'ATR 用 Wilder 平滑（關閉＝真實波幅的簡單平均）')), line(color(st, 'up_color', '多頭'), color(st, 'dn_color', '空頭'), width(st))),
      box('McGinley Dynamic', line(check(mg, 'on', '顯示'), number(mg, 'period', '週期', 1, 200)), line(color(mg, 'color', '顏色'), width(mg))),
      box('畫面', line(el('label', {}, '配色', themes), el('label', {}, night, '日 K 含夜盤'))),
    );
  }
  function applyTheme() {
    document.documentElement.dataset.theme = app.prefs.theme;
    app.chart.theme();
    app.desk.equityChart = null;
    if (host) host.theme(app.chart.color('--panel'), app.prefs.theme === 'light');
    if (app.engine) app.show(true);
  }
  $('open-ind').addEventListener('click', () => { setPlaying(false); indicatorForm(); $('dlg-ind').showModal(); });
  $('i-close').addEventListener('click', () => $('dlg-ind').close());

  // ---- 帳戶設定表單（新模擬與中途修改共用） ----------------------------------------
  function cfgForm(box, cfg, id) {
    const num = (key, label, value, max, step = 1) => `<label>${label}<input id="${id}-${key}" type="number" min="0" max="${max}" step="${step}" value="${value}" required></label>`;
    const check = (key, label) => `<label class="check"><input id="${id}-${key}" type="checkbox"${cfg[key] ? ' checked' : ''}>${label}</label>`;
    box.innerHTML = `<div class="three">${Object.entries(T.PRODUCTS).map(([k, p]) => num(`fee-${k}`, `${p.name}手續費（每口單邊）`, cfg.fees[k], 10000)).join('')}</div>`
      + num('tax', '期交稅（契約金額的十萬分之）', cfg.tax, 100, 0.1) + num('slip', '市價、觸價、停損的滑價（點）', cfg.slip, 100)
      + `<label>大台原始保證金<select id="${id}-marginMode"><option value="history">依當時期交所公告</option><option value="fixed">固定金額</option></select></label>`
      + num('margin', '固定保證金（元，小台 1/4、微台 1/20）', cfg.margin, 100000000)
      + check('touchFill', '限價碰到就成交（預設要穿過 1 點）') + check('autoFlat', '每盤收盤前自動平倉') + check('autoRoll', '結算日自動轉倉（預設到期結算）');
    const mode = $(`${id}-marginMode`), fixed = $(`${id}-margin`), sync = () => { fixed.disabled = mode.value !== 'fixed'; };
    mode.value = cfg.marginMode; mode.addEventListener('change', sync); sync();
  }
  function readCfg(id, base) {
    const v = (key) => $(`${id}-${key}`).value, on = (key) => $(`${id}-${key}`).checked;
    return T.normalize({
      ...base, fees: Object.fromEntries(Object.keys(T.PRODUCTS).map((k) => [k, v(`fee-${k}`)])), tax: v('tax'), slip: v('slip'), marginMode: v('marginMode'), margin: v('margin'),
      touchFill: on('touchFill'), autoFlat: on('autoFlat'), autoRoll: on('autoRoll'),
    });
  }
  $('open-cfg').addEventListener('click', () => { setPlaying(false); $('cfg-msg').textContent = ''; cfgForm($('edit-cfg'), app.engine.cfg, 'c'); $('dlg-cfg').showModal(); });
  $('c-cancel').addEventListener('click', () => $('dlg-cfg').close());
  $('cfg-form').addEventListener('submit', (e) => {
    e.preventDefault();
    try { app.engine.broker.cfg = readCfg('c', app.engine.cfg); } catch (err) { $('cfg-msg').textContent = err.message; return; }
    app.prefs.cfg = app.engine.cfg; app.savePrefs();
    app.dirty = true; app.save(); app.show(true);
    $('dlg-cfg').close();
  });

  // ---- 新模擬與紀錄 ---------------------------------------------------------------
  let data = null; // {info, cols}
  const markets = {}; // 全日盤／只有日盤各建一次
  const marketFor = (dayOnly) => (markets[dayOnly] ||= new T.Market(data.cols, data.info, dayOnly));
  const isoDay = (minute) => new Date(minute * 60000).toISOString().slice(0, 10);

  function start(engine, meta) {
    app.engine = engine; app.meta = meta;
    app.startIndex = engine.mkt.find(engine.startT);
    app._rangeFor = null;
    app.desk.center = null; app.desk.equityChart = null;
    app.desk.setPrice(null);
    $('goto').value = ''; $('goto').disabled = $('goto-btn').disabled = !!meta.blind;
    engine.broker.events = [];
    $('dlg-new').close();
    app.chart.open(app.prefs.tf);
    app.chart.loadDrawings(engine.cfg.dayOnly);
    app.review.open();
    app.show(true);
    app.dirty = true;
    app.save();
  }
  async function openNew() {
    setPlaying(false);
    await app.save();
    const cfg = T.normalize({ ...app.prefs.cfg }), first = data.info.start, last = isoDay(data.cols.t[data.info.count - 1]);
    $('n-start').min = first; $('n-start').max = last;
    if (!$('n-start').value) $('n-start').value = first;
    $('n-capital').value = cfg.capital;
    $('n-session').value = cfg.dayOnly ? 'day' : 'all';
    cfgForm($('new-cfg'), cfg, 'n');
    $('new-msg').textContent = $('import-msg').textContent = '';
    const { coarse, missing, demo } = data.info;
    $('data-note').textContent = `${demo ? '示範模式：價格是隨機產生的，不是真實行情。' : ''}可選 ${first} ～ ${last}。`
      + (coarse.length ? `${coarse.join('、')} 只有 5 分 K，這段期間以 5 分鐘為最小單位。` : '') + (missing.length ? `${missing.join('、')} 沒有資料，會直接跳過。` : '');
    $('n-cancel').hidden = !app.engine;
    await listSaved();
    if (!$('dlg-new').open) $('dlg-new').showModal();
  }
  async function listSaved() {
    const list = await get('/api/sessions').catch(() => []);
    $('saved').hidden = !list.length;
    $('saved-list').replaceChildren(...list.map((s) => {
      const li = document.createElement('li'), info = document.createElement('div'), small = document.createElement('small');
      const gain = s.equity - s.capital;
      info.textContent = s.name || '未命名';
      small.textContent = `${s.blind ? '隱藏日期' : `${isoDay(s.from)} 起，走到 ${isoDay(s.to)}`}・${s.dayOnly ? '日盤' : '日夜盤'}・權益 ${app.money(s.equity)}（${gain >= 0 ? '+' : ''}${app.money(gain)}）・${s.trades} 筆`;
      if (s.review) {
        const { file, count, gross, net, from, to } = s.review;
        info.textContent = `匯入的明細：${file}`;
        small.textContent = `${isoDay(from)} ～ ${isoDay(to)}・${count} 筆・${gross ? '損益（未扣費用）' : '淨損益'} ${net >= 0 ? '+' : ''}${app.money(net)}`;
      }
      info.append(small);
      const go = Object.assign(document.createElement('button'), { type: 'button', className: 'btn', textContent: s.review ? '開啟' : '接續' });
      go.addEventListener('click', async () => {
        try {
          const saved = await get(`/api/sessions/${s.id}`);
          if (saved.meta.review) setTf(10);
          start(new T.Engine(marketFor(saved.cfg.dayOnly), saved.cfg, 0, saved), saved.meta);
        } catch (err) { console.error(err); $('new-msg').textContent = '這場模擬讀取失敗'; }
      });
      const del = Object.assign(document.createElement('button'), { type: 'button', className: 'btn', textContent: '刪除' });
      let armed = false;
      del.addEventListener('click', async () => { // 按兩次才刪
        if (!armed) { armed = true; del.textContent = '確定刪除？'; setTimeout(() => { armed = false; del.textContent = '刪除'; }, 3000); return; }
        await post(`/api/sessions/${s.id}/delete`, {});
        if (app.meta && app.meta.id === s.id) app.meta.id = newId(); // 正在玩的這場被刪：之後存成新的一筆
        listSaved();
      });
      li.append(info, go, del);
      return li;
    }));
  }
  const newId = () => Date.now().toString(36) + Math.random().toString(36).slice(2, 6);
  $('open-new').addEventListener('click', openNew);
  $('n-cancel').addEventListener('click', () => $('dlg-new').close());
  $('dlg-new').addEventListener('cancel', (e) => { if (!app.engine) e.preventDefault(); });
  $('n-random').addEventListener('click', () => { // 留至少約兩個月可以玩
    const lo = Date.parse(data.info.start), hi = Math.max(lo, data.cols.t[data.info.count - 1] * 60000 - 60 * 86400000);
    $('n-start').value = new Date(lo + Math.random() * (hi - lo)).toISOString().slice(0, 10);
  });
  $('new-form').addEventListener('submit', (e) => {
    e.preventDefault();
    try {
      const cfg = readCfg('n', { capital: $('n-capital').value, dayOnly: $('n-session').value === 'day' });
      const at = Date.parse($('n-start').value) / 60000 + 525; // 起始日 08:45 日盤開盤
      const mkt = marketFor(cfg.dayOnly);
      app.prefs.cfg = cfg; app.savePrefs();
      start(new T.Engine(mkt, cfg, at), { id: newId(), name: $('n-name').value.trim(), blind: $('n-blind').checked });
    } catch (err) {
      if (!(err instanceof T.OrderError)) throw err;
      $('new-msg').textContent = err.message;
    }
  });

  // ---- 版面 -------------------------------------------------------------------
  $('split').addEventListener('pointerdown', (e) => {
    const box = document.querySelector('.desk'), y = e.clientY, h = box.clientHeight;
    $('split').setPointerCapture(e.pointerId);
    const move = (ev) => { app.prefs.desk = Math.round(Math.min(window.innerHeight * 0.6, Math.max(90, h + y - ev.clientY))); setDesk(); };
    $('split').addEventListener('pointermove', move);
    $('split').addEventListener('pointerup', () => { $('split').removeEventListener('pointermove', move); app.savePrefs(); }, { once: true });
  });
  const setDesk = () => document.documentElement.style.setProperty('--desk', `${app.prefs.desk}px`);

  // ---- 啟動 -------------------------------------------------------------------
  function merge(base, saved) { // 存檔的偏好蓋在預設值上；欄位型別不對就用預設
    const out = structuredClone(base);
    for (const [key, value] of Object.entries(saved || {})) {
      if (key === 'ma' && Array.isArray(value)) out.ma.forEach((m) => Object.assign(m, value.find((x) => x && x.period === m.period)));
      else if (['supertrend', 'mcginley'].includes(key)) Object.assign(out[key], value);
      else if (key in base) out[key] = value;
    }
    if (!SPEEDS[out.speed]) out.speed = base.speed;
    return out;
  }
  async function boot() {
    new EventSource('/api/alive'); // 讓程式知道視窗還開著
    app.prefs = merge(PREFS, await get('/api/prefs').catch(() => ({})));
    app.chart = new ChartView(app);
    app.desk = new TradeDesk(app);
    app.review = new TradeReview(app);
    app.desk.mode = app.prefs.mode; app.desk.product = app.prefs.product;
    $('step').value = String(app.prefs.ladder);
    $('pause-fill').checked = app.prefs.pauseFill; $('pause-open').checked = app.prefs.pauseOpen;
    applyTheme(); chips(); setSpeed(app.prefs.speed); setTf(app.prefs.tf); setDesk();
    for (;;) {
      const s = await get('/api/status').catch(() => ({ state: 'error', message: '連不到模擬程式，請重新開啟' }));
      if (s.state === 'ready') break;
      if (s.state === 'error') { $('load-text').textContent = `載入失敗：${s.message}`; $('load-bar').hidden = true; return; }
      $('load-text').textContent = s.total ? `準備歷史資料 ${s.label}（${s.done}/${s.total}）` : '準備歷史資料…';
      if (s.total) $('load-help').textContent = '第一次要向富果下載近三年的 1 分 K，約需幾分鐘；下載過的月份會留在電腦裡，之後很快。';
      if (s.total) { $('load-bar').max = s.total; $('load-bar').value = s.done; }
      await new Promise((r) => { setTimeout(r, 500); });
    }
    $('load-text').textContent = '讀取 K 棒…';
    const [info, buffer] = await Promise.all([get('/api/data'), load('/api/minutes').then((r) => r.arrayBuffer())]);
    data = { info, cols: T.Market.decode(buffer, info.count) };
    $('loading').hidden = true;
    await openNew();
  }
  setInterval(() => app.save(), 10000);
  document.addEventListener('visibilitychange', () => {
    if (!document.hidden) return;
    if (host && app.playing) setPlaying(false); // 手機切到別的 App 或關螢幕：先暫停，回來才不會錯過行情
    app.save();
  });
  window.replayBooted = true; // 檔案都載到了，index.html 不用再重新整理
  boot().catch((err) => { console.error(err); $('load-text').textContent = `啟動失敗：${err.message}`; });
})();
