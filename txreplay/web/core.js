/* 歷史模擬交易的核心：行情重播、K 線合成、指標、撮合與帳務。全部是純計算，不碰畫面，可在 node 測試。

   時間一律是「台北時間從 1970-01-01 起的分鐘數」（帳務紀錄用秒）。
   每根 1 分 K 依序走 4 步：開盤 → 先走一端 → 再走另一端 → 收盤（收紅先低後高、收黑先高後低），
   撮合時把相鄰兩步之間當成連續走過去，所以停損、停利、觸價會依價格碰到的先後成交。

   撮合原則（寧可保守）：
   - 市價、觸價、停損：成交價再加上滑價。跳空越過停損或觸價時，成交在跳空後的價格。
   - 限價、停利：預設要「穿過」限價 1 點才算成交（剛好碰到不知道排不排得到）；開盤跳空有利時成交在開盤價。
   - 同一分鐘裡停利之後還會碰到停損，當作先停損（1 分 K 看不出真正的先後）。 */
const TXCORE = (() => {
  const TREND = typeof TXTREND !== 'undefined' ? TXTREND : require('../../txchart/web/trend-calc.js');

  const BUY = 1, SELL = -1;
  const PRODUCTS = {
    TX: { name: '大台', point: 200, ratio: 1 },
    MTX: { name: '小台', point: 50, ratio: 1 / 4 },
    TMF: { name: '微台', point: 10, ratio: 1 / 20 },
  };
  const TYPES = { market: '市價', limit: '限價', stop: '觸價' };
  const DAY = 1440;
  const DAY_OPEN = 525, DAY_CLOSE = 825, NIGHT_OPEN = 900, NIGHT_CLOSE = 300; // 08:45、13:45、15:00、05:00
  const SETTLE = 811; // 結算日 13:30 收盤；收盤那筆有時另成 13:30 的一根，仍是舊合約，所以從 13:31 起找
  const DAY_LEN = 300, NIGHT_LEN = 840;
  const STEPS = 4, STEP_SEC = [0, 20, 40, 59];
  const MAX_QTY = 100, MAX_WORKING = 50;
  const LIQUIDATION = 0.25; // 風險指標低於 25% 代為沖銷
  const MAINT_RATIO = 0.767; // 維持保證金 ÷ 原始保證金（期交所公告約 76.7%，千元四捨五入）

  // 大台原始保證金，[一般交易時段結束後生效的日期, 金額]。取自期交所公告與新聞報導；
  // 查不到的調整沒有列，沿用前一次（例如 2024-05～08、2026-03～05 之間可能還有）。
  const MARGINS = [
    ['2023-01-01', 167000], ['2024-02-05', 184000], ['2024-05-17', 218000], ['2024-08-22', 292000],
    ['2024-09-27', 322000], ['2024-11-01', 338000], ['2025-04-16', 356000], ['2025-08-07', 306000],
    ['2025-10-23', 322000], ['2025-11-04', 338000], ['2025-12-31', 356000], ['2026-01-27', 374000],
    ['2026-02-11', 412000], ['2026-03-11', 454000], ['2026-05-27', 578000], ['2026-06-18', 636000],
    ['2026-08-12', 701000],
  ].map(([d, amount]) => [Date.parse(d) / 60000 + DAY_CLOSE, amount]);
  function announcedMargin(minute) {
    let amount = MARGINS[0][1];
    for (const [from, value] of MARGINS) { if (minute < from) break; amount = value; }
    return amount;
  }

  const DEFAULTS = {
    capital: 1000000,
    fees: { TX: 50, MTX: 25, TMF: 15 }, // 每口單邊
    tax: 2, // 期交稅：契約金額的十萬分之幾，買賣都收
    slip: 1, // 市價、觸價、停損的滑價點數
    marginMode: 'history', // history＝依當時公告；fixed＝固定金額
    margin: 701000, // 固定金額（大台一口）
    dayOnly: false, // 只播日盤
    touchFill: false, // 限價碰到就成交（預設要穿過）
    autoFlat: false, // 每盤收盤前自動平倉
    autoRoll: false, // 結算日自動轉倉
  };

  const weekday = (day) => (((day + 4) % 7) + 7) % 7; // 0＝週日
  const dayOf = (minute) => Math.floor(minute / DAY);
  const isNight = (minute) => { const m = ((minute % DAY) + DAY) % DAY; return m >= NIGHT_OPEN || m <= NIGHT_CLOSE; };
  function sessionStart(minute) {
    const m = ((minute % DAY) + DAY) % DAY, d = minute - m;
    if (m >= NIGHT_OPEN) return d + NIGHT_OPEN;
    if (m <= NIGHT_CLOSE) return d - DAY + NIGHT_OPEN;
    return d + DAY_OPEN;
  }
  function thirdWednesday(year, month) { // month 0～11，回傳日序
    const first = Date.UTC(year, month, 1) / 86400000;
    return first + ((3 - weekday(first) + 7) % 7) + 14;
  }

  // ---- 行情資料 ---------------------------------------------------------------
  class Market {
    // cols：{t,o,h,l,c,v} 等長陣列；info：伺服器給的 daily、coarse；dayOnly：拿掉夜盤
    constructor(cols, info = {}, dayOnly = false) {
      if (dayOnly) {
        const keep = [];
        for (let i = 0; i < cols.t.length; i++) if (!isNight(cols.t[i])) keep.push(i);
        const pick = (a) => Int32Array.from(keep, (i) => a[i]);
        cols = { t: pick(cols.t), o: pick(cols.o), h: pick(cols.h), l: pick(cols.l), c: pick(cols.c), v: pick(cols.v) };
      }
      Object.assign(this, cols);
      this.n = cols.t.length;
      this.dayOnly = dayOnly;
      this.daily = info.daily || { regular: [], night: [] };
      this.coarse = new Set((info.coarse || []).map((m) => m.replace('-', '')));
      this._sessions();
      this._settlements();
    }
    static decode(buffer, count) {
      const col = (k) => new Int32Array(buffer, k * count * 4, count);
      return { t: col(0), o: col(1), h: col(2), l: col(3), c: col(4), v: col(5) };
    }
    _sessions() {
      const { t, n } = this, list = [];
      this.sess = new Int32Array(n);
      let cur = null;
      for (let i = 0; i < n; i++) {
        if (!cur || t[i] < cur.start || t[i] > cur.end) {
          const start = sessionStart(t[i]), night = isNight(t[i]);
          cur = { start, end: start + (night ? NIGHT_LEN : DAY_LEN), night, a: i, b: i, day: 0 };
          list.push(cur);
        }
        cur.b = i + 1;
        this.sess[i] = list.length - 1;
      }
      // 夜盤算下一個交易日：用資料裡實際的下一個日盤，國定假日才不會算錯；最後一個夜盤用下一個平日
      let next = null;
      for (let k = list.length - 1; k >= 0; k--) {
        const s = list[k];
        if (!s.night) next = s.day = dayOf(s.start);
        else if (next !== null) s.day = next;
        else { let d = dayOf(s.start) + 1; while (weekday(d) === 0 || weekday(d) === 6) d++; s.day = d; }
      }
      this.sessions = list;
    }
    _settlements() {
      // 結算日＝第三個週三，遇休市順延到下一個有日盤的日子。settle：到期後的第一根 K → 結算日
      this.settle = new Map();
      const days = this.sessions.filter((s) => !s.night).map((s) => dayOf(s.start));
      if (!days.length) return;
      const first = new Date(days[0] * 86400000), last = days[days.length - 1];
      let y = first.getUTCFullYear(), m = first.getUTCMonth();
      for (;;) {
        const w = thirdWednesday(y, m);
        if (w > last) break;
        const day = days.find((d) => d >= w);
        if (w >= days[0] && day !== undefined) {
          const i = this.find(day * DAY + SETTLE);
          if (i > 0 && i < this.n) this.settle.set(i, day);
        }
        if (++m === 12) { m = 0; y++; }
      }
    }
    find(minute) { // 第一根時間 ≥ minute 的 K
      let lo = 0, hi = this.n;
      while (lo < hi) { const mid = (lo + hi) >> 1; if (this.t[mid] < minute) lo = mid + 1; else hi = mid; }
      return lo;
    }
    span(i) { // 這根 K 涵蓋幾分鐘（只有 5 分 K 的月份是 5）
      if (!this.coarse.size) return 1;
      const d = new Date(this.t[i] * 60000);
      return this.coarse.has(`${d.getUTCFullYear()}${String(d.getUTCMonth() + 1).padStart(2, '0')}`) ? 5 : 1;
    }
    path(i) {
      const { o, h, l, c } = this;
      return c[i] >= o[i] ? [o[i], l[i], h[i], c[i]] : [o[i], h[i], l[i], c[i]];
    }
    isLastOfSession(i) { return i + 1 === this.sessions[this.sess[i]].b; }
    prevClose(i) { // 上一個交易日收盤（漲跌的基準）
      const day = this.sessions[this.sess[i]].day;
      let k = this.sess[i];
      while (k >= 0 && this.sessions[k].day === day) k--;
      return k >= 0 ? this.c[this.sessions[k].b - 1] : null;
    }
  }

  // ---- 合成 K 線 --------------------------------------------------------------
  // tf：1、5、10、60 或 'D'。只看得到游標（第 i 根的第 k 步）以前的價格，進行中的 K 棒跟著變動
  class Series {
    constructor(mkt, tf, withNight = true) {
      this.mkt = mkt; this.tf = tf; this.withNight = withNight;
      this.clear();
    }
    clear() { this.t = []; this.o = []; this.h = []; this.l = []; this.c = []; this.v = []; this.next = 0; this.first = 0; this.hold = null; }
    get length() { return this.t.length; }
    key(i) {
      const s = this.mkt.sessions[this.mkt.sess[i]];
      if (this.tf === 'D') return s.night && !this.withNight ? null : s.day * DAY;
      const len = s.end - s.start;
      const idx = Math.min(Math.floor((this.mkt.t[i] - s.start) / this.tf), Math.floor((len - 1) / this.tf));
      return s.start + idx * this.tf;
    }
    // 從 bars 根以前開始重建到游標
    rebuild(i, k, bars = 5000) {
      this.clear();
      let from = 0;
      if (this.tf !== 'D') {
        const guess = Math.max(0, i - bars * this.tf);
        from = this.mkt.sessions[this.mkt.sess[guess]].a;
      } else this._history();
      this.next = this.first = from;
      return this.advance(i, k);
    }
    get hasOlder() { return this.first > 0; }
    // 比已載入更早的時間（分鐘數）落在哪根 K：[相對第一根的根數（負的）, 那根的時間]，早於全部資料回傳 null
    locate(minutes) {
      const out = minutes.map(() => null), order = minutes.map((_, i) => i).sort((a, b) => minutes[b] - minutes[a]);
      let j = this.first - 1, at = 0, key = null;
      const back = () => { // 往前一根 K
        while (j >= 0) { const k = this.key(j--); if (k !== null && k !== key) { key = k; at--; return true; } }
        return false;
      };
      let more = back();
      for (const i of order) {
        while (more && key > minutes[i]) more = back();
        if (!more) break;
        out[i] = [at, key];
      }
      return out;
    }
    _history() { // 1 分 K 開始以前的日 K
      const firstDay = this.mkt.n ? this.mkt.sessions[0].day : Infinity;
      const map = new Map();
      const add = (rows) => rows.forEach(([d, o, h, l, c, v]) => {
        const day = Date.parse(d) / 86400000;
        if (day >= firstDay) return;
        const cur = map.get(day);
        if (!cur) map.set(day, [o, h, l, c, v]);
        else map.set(day, [cur[0], Math.max(cur[1], h), Math.min(cur[2], l), c, cur[4] + v]);
      });
      if (this.withNight && !this.mkt.dayOnly) add(this.mkt.daily.night);
      add(this.mkt.daily.regular);
      for (const day of [...map.keys()].sort((a, b) => a - b)) this._push(day * DAY, ...map.get(day));
    }
    _push(t, o, h, l, c, v) { this.t.push(t); this.o.push(o); this.h.push(h); this.l.push(l); this.c.push(c); this.v.push(v); }
    _add(key, o, h, l, c, v) {
      const e = this.t.length - 1;
      if (e >= 0 && this.t[e] === key) {
        if (h > this.h[e]) this.h[e] = h;
        if (l < this.l[e]) this.l[e] = l;
        this.c[e] = c; this.v[e] += v;
      } else this._push(key, o, h, l, c, v);
    }
    // 前進到第 i 根的第 k 步，回傳最早有變動的索引
    advance(i, k) {
      const m = this.mkt;
      if (this.hold) { // 先還原成「只有走完的分鐘」
        const e = this.t.length - 1;
        if (this.hold.added) { for (const a of [this.t, this.o, this.h, this.l, this.c, this.v]) a.pop(); }
        else { this.h[e] = this.hold.h; this.l[e] = this.hold.l; this.c[e] = this.hold.c; this.v[e] = this.hold.v; }
        this.hold = null;
      }
      const from = Math.max(0, this.t.length - 1);
      const stop = k === STEPS - 1 ? i + 1 : i;
      for (let j = this.next; j < stop; j++) {
        const key = this.key(j);
        if (key !== null) this._add(key, m.o[j], m.h[j], m.l[j], m.c[j], m.v[j]);
      }
      this.next = Math.max(this.next, stop);
      if (stop === i) {
        const key = this.key(i);
        if (key !== null) {
          const p = m.path(i).slice(0, k + 1), e = this.t.length - 1;
          const added = e < 0 || this.t[e] !== key;
          this.hold = added ? { added } : { added, h: this.h[e], l: this.l[e], c: this.c[e], v: this.v[e] };
          this._add(key, p[0], Math.max(...p), Math.min(...p), p[k], Math.round((m.v[i] * (k + 1)) / STEPS));
        }
      }
      return Math.min(from, Math.max(0, this.t.length - 1));
    }
  }

  // ---- 指標：均線、Supertrend、McGinley ----------------------------------------
  class Indicators {
    constructor(series, cfg) { this.series = series; this.configure(cfg); }
    configure(cfg) {
      this.cfg = cfg;
      this.sum = [0];
      this.st = TREND.stBlank(0);
      this.mg = [];
      this.update(0);
    }
    update(from) {
      const s = this.series, n = s.length, { supertrend: st, mcginley: mg } = this.cfg;
      this.sum.length = Math.min(this.sum.length, from + 1);
      for (let i = this.sum.length - 1; i < n; i++) this.sum[i + 1] = this.sum[i] + s.c[i];
      for (const key of Object.keys(this.st)) this.st[key].length = Math.min(this.st[key].length, from);
      this.mg.length = Math.min(this.mg.length, from);
      for (let i = this.st.trend.length; i < n; i++) TREND.stAt(s.h, s.l, s.c, i, st.period, st.mult, st.rma, this.st);
      for (let i = this.mg.length; i < n; i++) TREND.mgAt(s.c, i, mg.period, this.mg);
    }
    ma(i, period) { return i >= period - 1 ? (this.sum[i + 1] - this.sum[i + 1 - period]) / period : null; }
    trend(i) { return i >= 0 && i < this.st.trend.length ? TREND.stLine(this.st, i) : null; }
  }

  // ---- 帳戶與撮合 --------------------------------------------------------------
  class OrderError extends Error {}
  const whole = (value, name, lo, hi) => {
    const v = typeof value === 'string' && value.trim() === '' ? NaN : Number(value);
    if (value === null || value === undefined || !Number.isInteger(v) || v < lo || v > hi) {
      throw new OrderError(`${name}要是 ${lo.toLocaleString('en-US')}～${hi.toLocaleString('en-US')} 的整數`);
    }
    return v;
  };
  const optional = (value, name, lo, hi) => (value === null || value === undefined || value === '' ? null : whole(value, name, lo, hi));

  function normalize(cfg = {}) {
    const out = { ...DEFAULTS, ...cfg, fees: { ...DEFAULTS.fees, ...(cfg.fees || {}) } };
    out.capital = whole(out.capital, '初始資金', 1000, 10000000000);
    for (const key of Object.keys(PRODUCTS)) out.fees[key] = whole(out.fees[key], `${PRODUCTS[key].name}手續費`, 0, 10000);
    out.slip = whole(out.slip, '滑價', 0, 100);
    out.margin = whole(out.margin, '保證金', 1000, 100000000);
    out.tax = Number(out.tax);
    if (!(out.tax >= 0 && out.tax <= 100)) throw new OrderError('期交稅要在十萬分之 0～100 之間');
    if (out.marginMode !== 'fixed') out.marginMode = 'history';
    for (const key of ['dayOnly', 'touchFill', 'autoFlat', 'autoRoll']) out[key] = !!out[key];
    return out;
  }

  class Broker {
    constructor(cfg, state = null) {
      this.cfg = normalize(cfg);
      this.s = state || {
        balance: this.cfg.capital, positions: {}, orders: [], fills: [], trades: [], days: [], curve: [], notes: [],
        today: null, nextId: 1, peak: this.cfg.capital, maxdd: 0, maxddPct: 0, called: false, fee: 0, tax: 0,
      };
      this._open = this.s.orders.filter((o) => o.status === 'working'); // 掛單中的委託（每次變動換新陣列，可安全走訪）
      this.last = null; // 目前價格
      this.time = 0; // 秒
      this.events = []; // 給畫面的通知，畫面取走後清空
    }
    get working() { return this._open; }
    emit(type, text, extra = {}) { this.events.push({ type, text, time: this.time, ...extra }); }
    note(type, text) { this.s.notes.push({ time: this.time, text }); this.emit(type, text); }

    // ---- 保證金與權益 ----
    txMargin() { return this.cfg.marginMode === 'fixed' ? this.cfg.margin : announcedMargin(this.time / 60); }
    marginOf(product) { return this.txMargin() * PRODUCTS[product].ratio; }
    maintOf(product) { return Math.round((this.txMargin() * MAINT_RATIO) / 1000) * 1000 * PRODUCTS[product].ratio; }
    signed(product) { const p = this.s.positions[product]; return p ? p.side * p.qty : 0; }
    unrealized(product, price = this.last) {
      const p = this.s.positions[product];
      return p ? Math.round((price - p.avg) * p.side * p.qty * PRODUCTS[product].point) : 0;
    }
    account() {
      let floating = 0, used = 0, maint = 0, reserved = 0;
      for (const product of Object.keys(PRODUCTS)) {
        const pos = this.signed(product);
        floating += this.unrealized(product);
        used += Math.abs(pos) * this.marginOf(product);
        maint += Math.abs(pos) * this.maintOf(product);
        reserved += this._reserved(product, pos) * this.marginOf(product);
      }
      const equity = this.s.balance + floating;
      return {
        balance: this.s.balance, unrealized: floating, equity, used, maint, reserved,
        available: equity - used - reserved, risk: used ? (equity / used) * 100 : null,
      };
    }
    _reserved(product, pos, extra = null) { // 掛單全部成交時最多要多幾口保證金
      let buys = 0, sells = 0;
      for (const o of extra ? [...this._open, extra] : this._open) {
        if (o.product !== product || o.closeOnly) continue;
        if (o.side === BUY) buys += o.qty; else sells += o.qty;
      }
      return Math.max(Math.abs(pos + buys), Math.abs(pos - sells), Math.abs(pos)) - Math.abs(pos);
    }

    // ---- 下單 ----
    // req：{product, side, type, qty, price, tif:'ROD'|'IOC'|'FOK', closeOnly, tp, sl, trail}（後三個是點數）
    place(req) {
      if (this.last === null) throw new OrderError('還沒有報價');
      const product = req.product || 'TX';
      if (!PRODUCTS[product]) throw new OrderError('不支援的商品');
      if (req.side !== BUY && req.side !== SELL) throw new OrderError('請選擇買進或賣出');
      if (!TYPES[req.type]) throw new OrderError('不支援的委託種類');
      const o = {
        id: this.s.nextId, product, side: req.side, type: req.type, qty: whole(req.qty, '口數', 1, MAX_QTY),
        price: req.type === 'market' ? null : this._price(req.price), tif: ['IOC', 'FOK'].includes(req.tif) ? req.tif : 'ROD',
        closeOnly: !!req.closeOnly, tp: optional(req.tp, '停利點數', 1, 9999), sl: optional(req.sl, '停損點數', 1, 9999),
        trail: optional(req.trail, '移動停損點數', 1, 9999), time: this.time, status: 'working', fill: null, reason: '',
      };
      if (o.type === 'stop') { this._checkStop(o.side, o.price); o.tif = 'ROD'; }
      if (o.closeOnly && this.signed(product) * o.side >= 0) throw new OrderError(`沒有可以${o.side === BUY ? '買進' : '賣出'}平倉的${PRODUCTS[product].name}部位`);
      if (this.working.length >= MAX_WORKING) throw new OrderError(`最多同時掛 ${MAX_WORKING} 筆委託`);
      if (!o.closeOnly) this._checkMargin(o);
      this.s.nextId++;
      this.s.orders.push(o);
      this._open = [...this._open, o];
      this._tryNow(o);
      if (o.status === 'working' && o.type === 'limit' && o.tif !== 'ROD') this._close(o, 'cancelled', `${o.tif} 未能立即成交`);
      return o;
    }
    _price(value) {
      const price = whole(value, '價格', 1, 999999);
      if (Math.abs(price - this.last) > this.last * 0.1) throw new OrderError('價格超出漲跌停範圍（現價 ±10%）');
      return price;
    }
    _checkStop(side, price) {
      if ((price - this.last) * side <= 0) throw new OrderError(`觸價${side === BUY ? '買進要高於' : '賣出要低於'}現價 ${this.last.toLocaleString('en-US')}`);
    }
    _checkMargin(o) {
      const pos = this.signed(o.product), a = this.account();
      const more = (this._reserved(o.product, pos, o) - this._reserved(o.product, pos)) * this.marginOf(o.product);
      if (more > 0 && a.available < more) {
        throw new OrderError(`可用保證金不足：還需要 ${Math.round(more).toLocaleString('en-US')} 元，目前可用 ${Math.max(0, Math.floor(a.available)).toLocaleString('en-US')} 元`);
      }
    }
    // 下單或改價當下就能成交的，立刻成交
    _tryNow(o) {
      const market = this.last + o.side * this.cfg.slip;
      if (o.type === 'market') this._fillOrder(o, market);
      else if (o.type === 'limit') { // 加上滑價（當作買賣價差）後仍不比限價差才算立刻成交，否則掛著等
        if ((market - o.price) * o.side <= 0) this._fillOrder(o, market);
        else if (this.cfg.touchFill && (this.last - o.price) * o.side <= 0) this._fillOrder(o, o.price);
      }
    }
    amend(id, { price, qty } = {}) {
      const o = this._working(id);
      const next = { price: price === undefined ? o.price : this._price(price), qty: qty === undefined ? o.qty : whole(qty, '口數', 1, MAX_QTY) };
      if (o.type === 'stop') this._checkStop(o.side, next.price);
      if (next.qty > o.qty && !o.closeOnly) this._checkMargin({ ...o, qty: next.qty - o.qty });
      Object.assign(o, next);
      this._tryNow(o);
      return o;
    }
    _working(id) {
      const o = this._open.find((x) => x.id === id);
      if (!o) throw new OrderError('這筆委託已成交或已取消');
      return o;
    }
    cancel(id) { this._close(this._working(id), 'cancelled', '使用者取消'); }
    cancelAll(reason = '使用者取消', filter = () => true) { const list = this.working.filter(filter); list.forEach((o) => this._close(o, 'cancelled', reason)); return list.length; }
    _done(o, status) { o.status = status; o.done = this.time; this._open = this._open.filter((x) => x !== o); }
    _close(o, status, reason) { o.reason = reason; this._done(o, status); }

    flatten(product, reason = '市價平倉') {
      const p = this.s.positions[product];
      if (!p) throw new OrderError('目前沒有部位');
      this._execute(product, -p.side, p.qty, this.last - p.side * this.cfg.slip, reason);
    }
    flattenAll(reason) { for (const product of Object.keys(this.s.positions)) this.flatten(product, reason); }
    reverse(product) { // 反手：平掉後開同口數的反向部位
      const p = this.s.positions[product];
      if (!p) throw new OrderError('目前沒有部位');
      return this.place({ product, side: -p.side, type: 'market', qty: Math.min(p.qty * 2, MAX_QTY) });
    }
    // 部位的停利價、停損價、移動停損點數；null 取消
    protect(product, { tp, sl, trail }) {
      const p = this.s.positions[product];
      if (!p) throw new OrderError('目前沒有部位');
      const now = this.last.toLocaleString('en-US'), long = p.side === BUY;
      const next = { tp: p.tp, sl: p.sl, trail: p.trail };
      if (tp !== undefined) next.tp = optional(tp, '停利價', 1, 999999);
      if (sl !== undefined) next.sl = optional(sl, '停損價', 1, 999999);
      if (trail !== undefined) next.trail = optional(trail, '移動停損點數', 1, 9999);
      if (tp !== undefined && next.tp !== null && (next.tp - this.last) * p.side <= 0) throw new OrderError(`停利價要${long ? '高於' : '低於'}現價 ${now}`);
      if (sl !== undefined && next.sl !== null && (next.sl - this.last) * p.side >= 0) throw new OrderError(`停損價要${long ? '低於' : '高於'}現價 ${now}`);
      if (next.trail !== p.trail) p.best = this.last; // 從現在開始追蹤
      Object.assign(p, next);
    }
    // 目前有效的停損價（固定停損與移動停損取較近的）
    static stopOf(p) {
      const trailing = p.trail ? p.best - p.side * p.trail : null;
      if (p.sl === null || p.sl === undefined) return trailing;
      if (trailing === null) return p.sl;
      return p.side === BUY ? Math.max(p.sl, trailing) : Math.min(p.sl, trailing);
    }

    // ---- 成交 ----
    _fillOrder(o, price) {
      const pos = this.signed(o.product);
      let qty = o.qty;
      if (o.closeOnly) {
        qty = Math.min(qty, pos * o.side < 0 ? Math.abs(pos) : 0);
        if (!qty) { this._close(o, 'cancelled', '已沒有部位可平'); return; }
      }
      const after = Math.abs(pos + o.side * qty);
      if (after > Math.abs(pos)) {
        const a = this.account(), need = a.used + (after - Math.abs(pos)) * this.marginOf(o.product);
        if (a.equity < need) {
          this._close(o, 'rejected', '保證金不足');
          this.note('reject', `委託 ${o.id} 觸發時保證金不足，已取消`);
          return;
        }
      }
      o.fill = price; o.filled = qty;
      this._done(o, 'filled');
      this._execute(o.product, o.side, qty, price, TYPES[o.type], o);
    }
    _execute(product, side, qty, price, reason, o = null) {
      const s = this.s, point = PRODUCTS[product].point;
      const fee = this.cfg.fees[product] * qty, tax = Math.round((price * point * qty * this.cfg.tax) / 100000);
      s.balance -= fee + tax; s.fee += fee; s.tax += tax;
      const today = this._today();
      today.fee += fee; today.tax += tax;
      let pos = s.positions[product], left = qty, costLeft = fee + tax, net = null;
      if (pos && pos.side !== side) {
        const closing = Math.min(qty, pos.qty);
        const gross = Math.round((price - pos.avg) * pos.side * closing * point);
        const inCost = Math.round((pos.cost * closing) / pos.qty), outCost = Math.round((costLeft * closing) / qty);
        net = gross - inCost - outCost;
        s.balance += gross;
        today.gross += gross; today.net += net; today.trades++;
        s.trades.push({
          product, side: pos.side, qty: closing, entry: pos.avg, exit: price, t0: pos.time, t1: this.time,
          points: (price - pos.avg) * pos.side, gross, cost: inCost + outCost, net, reason,
          mfe: Math.max(0, pos.side === BUY ? pos.hi - pos.avg : pos.avg - pos.lo),
          mae: Math.max(0, pos.side === BUY ? pos.avg - pos.lo : pos.hi - pos.avg),
        });
        pos.qty -= closing; pos.cost -= inCost; costLeft -= outCost; left -= closing;
        if (!pos.qty) { delete s.positions[product]; pos = null; }
      }
      if (left) {
        if (!pos) {
          pos = s.positions[product] = { product, side, qty: left, avg: price, cost: costLeft, time: this.time, tp: null, sl: null, trail: null, best: price, hi: price, lo: price };
        } else {
          pos.avg = (pos.avg * pos.qty + price * left) / (pos.qty + left);
          pos.qty += left; pos.cost += costLeft;
        }
        if (o) {
          if (o.tp) pos.tp = Math.round(pos.avg + side * o.tp);
          if (o.sl) pos.sl = Math.round(pos.avg - side * o.sl);
          if (o.trail) { pos.trail = o.trail; pos.best = price; }
        }
      }
      s.fills.push({ id: o ? o.id : null, product, side, qty, price, time: this.time, fee, tax, net, reason });
      const pnl = net === null ? '' : `，損益 ${net > 0 ? '+' : ''}${net.toLocaleString('en-US')} 元`;
      this.emit('fill', `${reason}：${side === BUY ? '買進' : '賣出'}${PRODUCTS[product].name} ${qty} 口 ${price.toLocaleString('en-US')}${pnl}`, { net });
    }

    // ---- 行情推進 ----
    // 從目前價格連續走到 to；rest 是同一分鐘裡接下來還會走到的價格
    move(to, rest = []) {
      const thr = this.cfg.touchFill ? 0 : 1, slip = this.cfg.slip;
      for (;;) {
        const from = this.last, dir = Math.sign(to - from);
        if (!dir) break;
        let hit = null;
        // rank：同一個價位時停損先於觸價、觸價先於限價與停利
        const offer = (level, rank, run) => {
          const x = dir > 0 ? Math.max(level, from) : Math.min(level, from);
          const dist = Math.abs(x - from);
          if ((to - x) * dir < 0) return;
          if (!hit || dist < hit.dist || (dist === hit.dist && rank < hit.rank)) hit = { x, dist, rank, run };
        };
        for (const p of Object.values(this.s.positions)) {
          const stop = Broker.stopOf(p);
          if (stop !== null && dir === -p.side) offer(stop, 0, (x) => this._execute(p.product, -p.side, p.qty, x - p.side * slip, this._stopReason(p, stop)));
          if (p.tp !== null && dir === p.side) {
            offer(p.tp + p.side * thr, 3, () => {
              const later = stop !== null && rest.some((r) => (r - stop) * p.side <= 0);
              if (later) this._execute(p.product, -p.side, p.qty, stop - p.side * slip, this._stopReason(p, stop));
              else this._execute(p.product, -p.side, p.qty, p.tp, '停利');
            });
          }
        }
        for (const o of this.working) {
          if (o.type === 'stop' && dir === o.side) offer(o.price, 1, (x) => this._fillOrder(o, x + o.side * slip));
          if (o.type === 'limit' && dir === -o.side) offer(o.price - o.side * thr, 2, () => this._fillOrder(o, o.price));
        }
        if (!hit) break;
        this._reach(hit.x);
        hit.run(hit.x);
      }
      this._reach(to);
    }
    // 價格直接跳到 to（換到下一分鐘的開盤）；opening：新的一盤開盤，限價單成交在開盤價
    jump(to, opening = false) {
      const thr = this.cfg.touchFill ? 0 : 1, slip = this.cfg.slip;
      const before = Object.values(this.s.positions);
      this.last = to;
      for (const p of before) {
        const stop = Broker.stopOf(p);
        if (stop !== null && (to - stop) * p.side <= 0) this._execute(p.product, -p.side, p.qty, to - p.side * slip, this._stopReason(p, stop));
        else if (p.tp !== null && (to - p.tp) * p.side >= thr) this._execute(p.product, -p.side, p.qty, opening ? to : p.tp, '停利');
      }
      for (const o of this.working) {
        if (o.status !== 'working') continue;
        if (o.type === 'stop' && (to - o.price) * o.side >= 0) this._fillOrder(o, to + o.side * slip);
        else if (o.type === 'limit' && (o.price - to) * o.side >= thr) this._fillOrder(o, opening ? to : o.price);
      }
      this._reach(to);
    }
    _stopReason(p, stop) { return p.trail && stop !== p.sl ? '移動停損' : '停損'; }
    _reach(price) {
      this.last = price;
      for (const p of Object.values(this.s.positions)) {
        if (price > p.hi) p.hi = price;
        if (price < p.lo) p.lo = price;
        if ((price - p.best) * p.side > 0) p.best = price;
      }
    }
    // 每一步之後：最大回撤、追繳、代為沖銷
    mark() {
      const s = this.s;
      if (!Object.keys(s.positions).length && s.balance === this._marked) return; // 空手而且餘額沒變：不用重算
      let a = this.account();
      if (a.used && a.equity < a.used * LIQUIDATION) {
        this.cancelAll('代為沖銷');
        this.note('liquidation', `風險指標低於 ${LIQUIDATION * 100}%，全部部位已代為沖銷`);
        this.flattenAll('代為沖銷');
        a = this.account();
      } else if (a.used && a.equity < a.maint) {
        if (!s.called) this.note('call', `權益數低於維持保證金 ${Math.round(a.maint).toLocaleString('en-US')} 元，盤後追繳通知`);
        s.called = true;
      } else s.called = false;
      if (a.equity > s.peak) s.peak = a.equity;
      const dd = s.peak - a.equity;
      if (dd > s.maxdd) s.maxdd = dd;
      const pct = s.peak > 0 ? (dd / s.peak) * 100 : 0;
      if (pct > s.maxddPct) s.maxddPct = pct;
      this._marked = Object.keys(s.positions).length ? null : s.balance;
    }
    // ---- 換盤、換日、結算 ----
    _today() {
      if (!this.s.today) this.s.today = { day: null, start: this.cfg.capital, gross: 0, net: 0, fee: 0, tax: 0, trades: 0 };
      return this.s.today;
    }
    beginDay(day) {
      const s = this.s;
      if (s.today && s.today.day === day) return;
      const equity = this.last === null ? s.balance : this.account().equity;
      if (s.today && s.today.day !== null) s.days.push({ ...s.today, end: equity });
      s.today = { day, start: equity, gross: 0, net: 0, fee: 0, tax: 0, trades: 0 };
    }
    endSession() { // 收盤：當盤有效的委託失效，記一點權益曲線
      const list = this.working;
      list.forEach((o) => this._close(o, 'expired', '收盤未成交'));
      if (list.length) this.note('expire', `收盤，${list.length} 筆未成交委託失效`);
      this.s.curve.push([this.time, this.account().equity]);
    }
    settle() { // 近月到期：以最後成交價代替最後結算價平倉，回傳到期前的部位（自動轉倉用）
      this.cancelAll('近月合約到期');
      const held = Object.values(this.s.positions).map((p) => ({ ...p }));
      if (!held.length) return [];
      this.note('settle', '近月合約到期，部位以到期前最後成交價結算');
      for (const p of held) this._execute(p.product, -p.side, p.qty, this.last, this.cfg.autoRoll ? '轉倉平倉' : '到期結算');
      return held;
    }
    roll(held, oldPrice) { // 在新近月的開盤價接回，停利停損依價差平移
      const shift = this.last - oldPrice;
      for (const p of held) {
        const need = this.account().used + p.qty * this.marginOf(p.product);
        if (this.account().equity < need) { this.note('reject', `保證金不足，${PRODUCTS[p.product].name}沒有轉倉`); continue; }
        this._execute(p.product, p.side, p.qty, this.last + p.side * this.cfg.slip, '轉倉建倉');
        const pos = this.s.positions[p.product];
        const ok = (level, sign) => level !== null && (level + shift - this.last) * p.side * sign > 0;
        pos.tp = ok(p.tp, 1) ? p.tp + shift : null;
        pos.sl = ok(p.sl, -1) ? p.sl + shift : null;
        pos.trail = p.trail;
        pos.best = this.last;
      }
    }
  }

  // ---- 重播 -------------------------------------------------------------------
  class Engine {
    // at：起始分鐘（從第一根 ≥ at 的 K 開盤開始）；saved：之前的存檔
    constructor(mkt, cfg, at, saved = null) {
      this.mkt = mkt;
      this.broker = new Broker(cfg, saved ? saved.state : null);
      this.i = Math.min(mkt.find(saved ? saved.t : at), mkt.n - 1);
      this.k = saved ? saved.k : 0;
      this.startT = saved ? saved.startT : mkt.t[this.i];
      this._sync();
      this.broker.last = this.price;
      if (!saved) {
        this.broker.beginDay(this.session.day);
        this.broker.s.curve.push([this.broker.time, this.broker.cfg.capital]);
      }
    }
    get cfg() { return this.broker.cfg; }
    get session() { return this.mkt.sessions[this.mkt.sess[this.i]]; }
    get price() { return this.mkt.path(this.i)[this.k]; }
    get minute() { return this.mkt.t[this.i]; }
    get seconds() { return this.mkt.t[this.i] * 60 + STEP_SEC[this.k] * this.mkt.span(this.i); }
    get ended() { return this.i === this.mkt.n - 1 && this.k === STEPS - 1; }
    _sync() { this.broker.time = this.seconds; }
    step() { // 走一步；走到資料盡頭回傳 false
      const { mkt, broker } = this;
      if (this.k < STEPS - 1) {
        this.k++;
        this._sync();
        const p = mkt.path(this.i);
        broker.move(p[this.k], p.slice(this.k + 1));
      } else {
        if (this.i + 1 >= mkt.n) return false;
        const i = this.i + 1, fresh = mkt.sess[i] !== mkt.sess[this.i], before = mkt.c[this.i];
        const held = mkt.settle.has(i) ? broker.settle() : [];
        if (fresh) broker.endSession();
        this.i = i; this.k = 0;
        this._sync();
        if (fresh) broker.beginDay(this.session.day);
        broker.jump(mkt.o[i], fresh);
        if (held.length && this.cfg.autoRoll) broker.roll(held, before);
        if (fresh) broker.emit('open', this.session.night ? '夜盤開盤' : '日盤開盤');
      }
      if (this.cfg.autoFlat && this.k === STEPS - 1 && mkt.isLastOfSession(this.i) && Object.keys(broker.s.positions).length) {
        broker.flattenAll('收盤平倉');
      }
      broker.mark();
      return true;
    }
    save() { return { t: this.minute, k: this.k, startT: this.startT, cfg: this.broker.cfg, state: this.broker.s }; }
  }

  // ---- 績效 -------------------------------------------------------------------
  function stats(broker) {
    const s = broker.s, a = broker.account();
    const group = (list) => {
      const wins = list.filter((t) => t.net > 0), losses = list.filter((t) => t.net <= 0);
      const sum = (l) => l.reduce((x, t) => x + t.net, 0), won = sum(wins), lost = -sum(losses);
      return {
        count: list.length, wins: wins.length, net: won - lost, winRate: list.length ? (wins.length / list.length) * 100 : null,
        avgWin: wins.length ? won / wins.length : null, avgLoss: losses.length ? lost / losses.length : null,
        factor: lost > 0 ? won / lost : null, expectancy: list.length ? (won - lost) / list.length : null,
        best: list.length ? Math.max(...list.map((t) => t.net)) : null, worst: list.length ? Math.min(...list.map((t) => t.net)) : null,
        hold: list.length ? list.reduce((x, t) => x + (t.t1 - t.t0), 0) / list.length : null,
      };
    };
    let streak = 0, maxStreak = 0;
    for (const t of s.trades) { streak = t.net <= 0 ? streak + 1 : 0; maxStreak = Math.max(maxStreak, streak); }
    return {
      all: group(s.trades), long: group(s.trades.filter((t) => t.side === BUY)), short: group(s.trades.filter((t) => t.side === SELL)),
      net: a.equity - broker.cfg.capital, roi: ((a.equity - broker.cfg.capital) / broker.cfg.capital) * 100,
      maxdd: s.maxdd, maxddPct: s.maxddPct, maxStreak, fee: s.fee, tax: s.tax,
    };
  }

  return {
    BUY, SELL, PRODUCTS, TYPES, DEFAULTS, DAY, STEPS, MARGINS, Market, Series, Indicators, Broker, Engine, OrderError,
    normalize, stats, announcedMargin, sessionStart, thirdWednesday, isNight,
  };
})();

if (typeof module !== 'undefined' && module.exports) module.exports = TXCORE;
