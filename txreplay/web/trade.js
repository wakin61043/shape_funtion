/* 下單匣（閃電下單、一般下單）與下方的部位、委託、成交、損益、帳務、績效表格。 */
class TradeDesk {
  constructor(app) {
    this.app = app;
    this.product = 'TX'; this.mode = 'flash'; this.type = 'limit'; this.tif = 'ROD'; this.oc = 'auto'; this.tab = 'pos';
    this.center = null; // 閃電下單中間那一格的價格
    this._bind();
  }
  $(id) { return document.getElementById(id); }
  get broker() { return this.app.engine.broker; }
  get step() { return Number(this.$('step').value); }
  val(id) { const v = this.$(id).value.trim(); return v === '' ? null : v; }
  seg(id, items, current, pick) {
    const box = this.$(id);
    if (box.dataset.key !== `${current}|${Object.keys(items)}`) {
      box.dataset.key = `${current}|${Object.keys(items)}`;
      box.replaceChildren(...Object.entries(items).map(([key, label]) => {
        const b = document.createElement('button');
        b.type = 'button'; b.textContent = label; b.setAttribute('aria-pressed', String(key === current));
        b.addEventListener('click', () => pick(key));
        return b;
      }));
    }
  }
  order(side, type, price = null, extra = {}) {
    return this.app.act(() => {
      const o = this.broker.place({ product: this.product, side, type, price, qty: this.val('qty'), tp: this.val('tp'), sl: this.val('sl'), trail: this.val('trail'), ...extra });
      if (o.status === 'cancelled') this.app.toast(`委託取消：${o.reason}`);
      if (o.status === 'working') this.app.toast(`已掛單：${side > 0 ? '買進' : '賣出'} ${o.qty} 口 ${TXCORE.TYPES[type]} ${o.price.toLocaleString('en-US')}`);
    });
  }

  _bind() {
    const { app } = this, $ = this.$;
    document.querySelector('.qty').addEventListener('click', (e) => {
      const { step, qty } = e.target.dataset;
      if (step) $('qty').value = Math.min(100, Math.max(1, (Number($('qty').value) || 0) + Number(step)));
      if (qty) $('qty').value = qty;
      if (step || qty) this.estimate();
    });
    $('mode').addEventListener('click', (e) => { if (e.target.dataset.mode) { this.mode = e.target.dataset.mode; app.prefs.mode = this.mode; app.savePrefs(); this.refresh(); } });
    document.querySelectorAll('[data-market]').forEach((b) => b.addEventListener('click', () => this.order(Number(b.dataset.market), 'market')));
    document.querySelectorAll('#ticket [data-side]').forEach((b) => b.addEventListener('click', () => {
      this.order(Number(b.dataset.side), this.type, this.type === 'market' ? null : this.val('price'), { tif: this.type === 'limit' ? this.tif : 'ROD', closeOnly: this.oc === 'close' });
    }));
    $('step').addEventListener('change', () => { app.prefs.ladder = this.step; app.savePrefs(); this.center = null; this.ladder(); });
    $('center').addEventListener('click', () => { this.center = null; this.ladder(); });
    $('cancel-all').addEventListener('click', () => app.act(() => { const n = this.broker.cancelAll(); app.toast(n ? `已刪除 ${n} 筆委託` : '沒有掛單'); }));
    $('ladder').addEventListener('pointerdown', () => { this.pressing = true; });
    // click 在 pointerup 之後才來（觸控會晚一點），等它處理完再恢復重畫
    for (const name of ['pointerup', 'pointercancel']) window.addEventListener(name, () => { if (this.pressing) setTimeout(() => { this.pressing = false; if (app.engine) this.ladder(); }, 80); });
    $('ladder').addEventListener('click', (e) => {
      this.pressing = false;
      const b = e.target.closest('button');
      if (!b) return;
      if (b.dataset.ids) { app.act(() => b.dataset.ids.split(',').forEach((id) => this.broker.cancel(Number(id)))); return; }
      this.order(Number(b.dataset.side), b.dataset.type, b.parentElement.dataset.price);
    });
    new ResizeObserver(() => { if (app.engine) this.ladder(); }).observe($('ladder'));
    $('use-last').addEventListener('click', () => this.setPrice(null));
    $('price-row').addEventListener('click', (e) => { if (e.target.dataset.tick) this.setPrice((Number($('price').value) || this.broker.last) + Number(e.target.dataset.tick)); });
    $('price').addEventListener('input', () => { this.typed = $('price').value !== ''; this.estimate(); });
    $('qty').addEventListener('input', () => this.estimate());
    $('mini').addEventListener('click', (e) => this._positionAction(e));
    $('tabs').addEventListener('click', (e) => { if (e.target.dataset.tab) { this.tab = e.target.dataset.tab; this.table(true); } });
    $('desk').addEventListener('click', (e) => this._positionAction(e));
    $('desk').addEventListener('change', (e) => {
      const { protect, amend, product } = e.target.dataset;
      if (protect) app.act(() => this.broker.protect(product, { [protect]: e.target.value }));
      if (amend) app.act(() => this.broker.amend(Number(amend), { [e.target.name]: e.target.value }));
      this.table(true); // 不合規則時還原成原本的值
    });
    $('csv').addEventListener('click', () => this.csv());
  }
  _positionAction(e) {
    const { act, product, id } = e.target.dataset;
    if (act === 'close') this.app.act(() => this.broker.flatten(product));
    if (act === 'reverse') this.app.act(() => this.broker.reverse(product));
    if (act === 'cancel') this.app.act(() => this.broker.cancel(Number(id)));
  }

  // ---- 更新畫面 ----
  refresh(force = false) {
    const names = Object.fromEntries(Object.entries(TXCORE.PRODUCTS).map(([k, p]) => [k, `${p.name} ${p.point}`]));
    this.seg('product', names, this.product, (key) => { this.product = key; this.app.prefs.product = key; this.app.savePrefs(); this.refresh(); });
    document.querySelectorAll('#mode button').forEach((b) => b.setAttribute('aria-selected', String(b.dataset.mode === this.mode)));
    this.$('flash').hidden = this.mode !== 'flash';
    this.$('ticket').hidden = this.mode !== 'ticket';
    this.mini();
    if (this.mode === 'flash') this.ladder(); else this.ticket();
    this.table(force);
  }
  mini() {
    const p = this.broker.s.positions[this.product], name = TXCORE.PRODUCTS[this.product].name;
    const html = p
      ? `<div><b class="${p.side > 0 ? 'up' : 'down'}">${name} ${p.side > 0 ? '多' : '空'} ${p.qty} 口</b> <span class="muted">均價 ${this.app.price(p.avg)}</span></div><div class="acts"><button class="btn small" type="button" data-act="close" data-product="${this.product}">平倉</button><button class="btn small" type="button" data-act="reverse" data-product="${this.product}">反手</button></div>${this.app.pnl(this.broker.unrealized(this.product), 'b')}`
      : `<div class="muted">${name}沒有部位</div>`;
    this._html('mini', html);
  }
  _html(id, html) { const el = this.$(id); if (el._html !== html) { el._html = html; el.innerHTML = html; } }

  ladder() {
    const box = this.$('ladder'), step = this.step, last = this.broker.last;
    if (this.pressing) return; // 手指或滑鼠按著時不重畫，放開才不會變成別的價位
    const rows = Math.max(9, Math.floor(box.clientHeight / (parseFloat(getComputedStyle(box).getPropertyValue('--row')) || 21)));
    const row = (price) => Math.floor(price / step) * step, now = row(last), half = Math.floor(rows / 2);
    // 價格走到上下四分之一才重新置中；游標在上面時除非快跑出畫面，否則不動，避免點錯價位
    const off = this.center === null ? Infinity : Math.abs(now - this.center) / step;
    if (off > (box.matches(':hover') ? half - 1 : half / 2)) this.center = now;
    const top = this.center + half * step;
    const orders = new Map();
    for (const o of this.broker.working) {
      if (o.product !== this.product) continue;
      const key = `${row(o.price)}|${o.side}|${o.type}`, cur = orders.get(key) || { qty: 0, ids: [] };
      cur.qty += o.qty; cur.ids.push(o.id); orders.set(key, cur);
    }
    const p = this.broker.s.positions[this.product], tags = new Map();
    const tag = (price, text) => price !== null && tags.set(row(price), (tags.get(row(price)) || '') + text);
    if (p) { tag(p.avg, '均'); tag(p.tp, '利'); tag(TXCORE.Broker.stopOf(p), '損'); }
    const range = this.app.sessionRange();
    let html = '';
    for (let i = 0; i < rows; i++) {
      const price = top - i * step;
      const cell = (side, type, enabled) => {
        const o = orders.get(`${price}|${side}|${type}`);
        const label = `${type === 'stop' ? '觸價' : ''}${side > 0 ? '買進' : '賣出'} ${price}`;
        return o ? `<button type="button" class="has" data-ids="${o.ids}" title="刪除 ${label}">${o.qty}</button>`
          : `<button type="button" data-side="${side}" data-type="${type}" aria-label="${label}"${enabled ? '' : ' disabled'}></button>`;
      };
      html += `<div class="lrow${price === now ? ' now' : price >= row(range.low) && price <= range.high ? ' day' : ''}" data-price="${price}">${cell(1, 'stop', price > last)}${cell(1, 'limit', true)}<span>${tags.has(price) ? `<em>${tags.get(price)}</em>` : ''}${price === now ? last : price}</span>${cell(-1, 'limit', true)}${cell(-1, 'stop', price < last)}</div>`;
    }
    this._html('ladder', html);
  }

  ticket() {
    this.seg('type', TXCORE.TYPES, this.type, (key) => { this.type = key; this.ticket(); });
    this.seg('tif', { ROD: 'ROD 當盤', IOC: 'IOC', FOK: 'FOK' }, this.tif, (key) => { this.tif = key; this.ticket(); });
    this.seg('oc', { auto: '自動', close: '只平倉' }, this.oc, (key) => { this.oc = key; this.ticket(); });
    this.$('price-row').hidden = this.type === 'market';
    this.$('tif-row').hidden = this.type !== 'limit';
    if (!this.typed && document.activeElement !== this.$('price')) this.$('price').value = this.broker.last;
    this.$('type-hint').textContent = {
      market: '用目前價格加滑價立刻成交。', limit: '價格到了才成交，收盤未成交就失效。', stop: '價格碰到後用市價成交（追突破或停損），收盤未成交就失效。',
    }[this.type];
    this.estimate();
  }
  // 委託價格：沒有自己填過就一直跟著現價；null＝改回跟著現價
  setPrice(price) {
    this.typed = price !== null;
    if (this.app.engine) this.$('price').value = this.typed ? price : this.broker.last;
    this.estimate();
  }
  estimate() {
    if (this.mode !== 'ticket' || !this.app.engine) return;
    const b = this.broker, p = TXCORE.PRODUCTS[this.product], qty = Number(this.val('qty')) || 0;
    const price = this.type === 'market' ? b.last : Number(this.val('price')) || 0, value = price * p.point * qty, m = this.app.money;
    const rows = [['契約價值', m(value)], ['原始保證金', m(b.marginOf(this.product) * qty)], ['手續費＋期交稅（單邊）', m(b.cfg.fees[this.product] * qty + Math.round((value * b.cfg.tax) / 100000))], ['每跳 1 點', m(p.point * qty)]];
    this._html('estimate', rows.map(([k, v]) => `<div><dt>${k}</dt><dd>${v} 元</dd></div>`).join(''));
  }

  table(force = false) {
    document.querySelectorAll('#tabs [data-tab]').forEach((b) => b.setAttribute('aria-selected', String(b.dataset.tab === this.tab)));
    this.$('csv').hidden = ['pos', 'stats'].includes(this.tab);
    const desk = this.$('desk');
    // 正在改價格欄位時不要重畫，輸入才不會被蓋掉
    if (!force && desk.contains(document.activeElement) && document.activeElement.tagName === 'INPUT') return;
    if (this.tab === 'stats') { this.stats(); return; }
    this.equityChart = null;
    this._html('desk', this[`_${this.tab}`]());
  }
  _table(head, rows, empty) {
    if (!rows.length) return `<p class="none">${empty}</p>`;
    const cls = (h) => (h[0] === '<' ? ' class="l"' : ''), name = (h) => h.replace('<', '');
    return `<table><thead><tr>${head.map((h) => `<th${cls(h)}>${name(h)}</th>`).join('')}</tr></thead><tbody>${rows.map((r) => `<tr>${r.map((c, i) => `<td${cls(head[i])}>${c}</td>`).join('')}</tr>`).join('')}</tbody></table>`;
  }
  _side(side, long = '買進', short = '賣出') { return `<span class="${side > 0 ? 'up' : 'down'}">${side > 0 ? long : short}</span>`; }
  _pos() {
    const { app, broker: b } = this, names = TXCORE.PRODUCTS;
    return this._table(['<商品', '<買賣', '口數', '均價', '現價', '點數', '未平倉損益', '停利價', '停損價', '移動停損點', '<時間', ''], Object.values(b.s.positions).map((p) => {
      const input = (key) => `<input type="number" step="1" min="1" placeholder="不設" data-protect="${key}" data-product="${p.product}" value="${p[key] ?? ''}" aria-label="${{ tp: '停利價', sl: '停損價', trail: '移動停損點數' }[key]}">`;
      return [names[p.product].name, this._side(p.side, '多', '空'), p.qty, app.price(p.avg), app.price(b.last), app.pnl(Math.round((b.last - p.avg) * p.side * 10) / 10), app.pnl(b.unrealized(p.product)), input('tp'), input('sl'), input('trail'), app.time(p.time),
        `<button class="btn small" type="button" data-act="close" data-product="${p.product}">平倉</button><button class="btn small" type="button" data-act="reverse" data-product="${p.product}">反手</button>`];
    }), '目前沒有部位');
  }
  _orders() {
    const { app } = this, names = { working: '委託中', filled: '全部成交', cancelled: '已取消', expired: '已失效', rejected: '已退單' };
    const list = this.broker.s.orders.slice(-300).reverse().sort((a, b) => (b.status === 'working') - (a.status === 'working'));
    return this._table(['編號', '<時間', '<商品', '<買賣', '<種類', '口數', '委託價', '成交價', '<狀態', ''], list.map((o) => {
      const live = o.status === 'working', edit = (key) => (live ? `<input type="number" name="${key}" min="1" step="1" value="${o[key]}" data-amend="${o.id}" aria-label="${key === 'qty' ? '口數' : '委託價'}">` : key === 'price' && o.price === null ? '市價' : app.price(o[key]));
      const extra = [o.closeOnly && '只平倉', o.tp && `利${o.tp}`, o.sl && `損${o.sl}`, o.trail && `移${o.trail}`].filter(Boolean).join(' ');
      return [o.id, app.time(o.time), TXCORE.PRODUCTS[o.product].name, this._side(o.side), `${TXCORE.TYPES[o.type]} ${o.type === 'limit' ? o.tif : ''} <span class="muted">${extra}</span>`, edit('qty'), edit('price'), o.fill === null ? '—' : app.price(o.fill),
        names[o.status] + (o.reason ? `<span class="muted">（${o.reason}）</span>` : ''), live ? `<button class="btn small" type="button" data-act="cancel" data-id="${o.id}">刪單</button>` : ''];
    }), '還沒有委託');
  }
  _fills() {
    const { app } = this;
    return this._table(['<時間', '<商品', '<買賣', '口數', '成交價', '手續費', '期交稅', '平倉淨損益', '<原因'], this.broker.s.fills.slice(-300).reverse().map((f) => [app.time(f.time), TXCORE.PRODUCTS[f.product].name, this._side(f.side), f.qty, app.price(f.price), app.money(f.fee), app.money(f.tax), f.net === null ? '—' : app.pnl(f.net), f.reason]), '還沒有成交');
  }
  _trades() {
    const { app } = this;
    return this._table(['<進場', '<出場', '<商品', '<多空', '口數', '進場價', '出場價', '點數', '費用', '淨損益', '最大浮盈', '最大浮虧', '<出場原因'], this.broker.s.trades.slice(-300).reverse().map((t) => [app.time(t.t0), app.time(t.t1), TXCORE.PRODUCTS[t.product].name, this._side(t.side, '多', '空'), t.qty, app.price(t.entry), app.price(t.exit), app.pnl(Math.round(t.points * 10) / 10), app.money(t.cost), app.pnl(t.net), `${app.price(t.mfe)} 點`, `${app.price(t.mae)} 點`, t.reason]), '還沒有平倉紀錄');
  }
  _days() {
    const { app, broker: b } = this;
    const all = [...b.s.days, { ...b.s.today, end: b.account().equity }].slice(-300).reverse();
    return this._table(['<交易日', '前日權益', '平倉損益', '手續費', '期交稅', '平倉筆數', '權益變動', '當日權益'], all.map((d) => [app.time(d.day * 86400, 'D'), app.money(d.start), app.pnl(d.gross), app.money(d.fee), app.money(d.tax), d.trades, app.pnl(d.end - d.start), app.money(d.end)]), '');
  }

  stats() {
    const { app } = this, desk = this.$('desk');
    if (!this.equityChart) {
      desk._html = null;
      desk.innerHTML = '<div class="stats"><div id="stats-table"></div><div id="equity"><h3>權益曲線（每盤收盤）</h3><div id="equity-chart"></div></div></div>';
      const L = window.LightweightCharts, c = (n) => app.chart.color(n);
      this.equityChart = L.createChart(this.$('equity-chart'), {
        autoSize: true, layout: { background: { color: c('--panel') }, textColor: c('--muted'), fontSize: 11, attributionLogo: false },
        grid: { vertLines: { visible: false }, horzLines: { color: c('--line') } }, rightPriceScale: { borderVisible: false },
        timeScale: { borderColor: c('--line'), tickMarkFormatter: (t, type) => app.tickMark(t, type) },
        localization: { locale: 'zh-TW', timeFormatter: (t) => app.time(t), priceFormatter: (v) => app.money(v) },
      });
      this.equityLine = this.equityChart.addSeries(L.BaselineSeries, {
        baseValue: { type: 'price', price: this.broker.cfg.capital }, lineWidth: 2, priceLineVisible: false,
        topLineColor: c('--up'), topFillColor1: c('--up') + '33', topFillColor2: c('--up') + '05',
        bottomLineColor: c('--down'), bottomFillColor1: c('--down') + '05', bottomFillColor2: c('--down') + '33',
      });
      this.equityKey = null;
    }
    const s = TXCORE.stats(this.broker), m = app.money, none = '—';
    const pct = (v) => (v === null ? none : `${(Math.round(v * 100) / 100 || 0).toFixed(2)}%`), num = (v) => (v === null ? none : v.toFixed(2)), cash = (v) => (v === null ? none : m(v)), gain = (v) => (v === null ? none : app.pnl(v));
    const hold = (v) => (v === null ? none : v < 3600 ? `${Math.round(v / 60)} 分` : v < 86400 ? `${(v / 3600).toFixed(1)} 小時` : `${(v / 86400).toFixed(1)} 天`);
    const rows = [
      ['平倉淨損益', (g) => app.pnl(g.net)], ['平倉筆數', (g) => g.count], ['勝率', (g) => pct(g.winRate)], ['獲利因子', (g) => num(g.factor)], ['每筆期望值', (g) => gain(g.expectancy)],
      ['平均獲利', (g) => cash(g.avgWin)], ['平均虧損', (g) => cash(g.avgLoss)], ['最大單筆獲利', (g) => gain(g.best)], ['最大單筆虧損', (g) => gain(g.worst)], ['平均持有', (g) => hold(g.hold)],
    ].map(([name, fn]) => `<tr><td>${name}</td><td>${fn(s.all)}</td><td>${fn(s.long)}</td><td>${fn(s.short)}</td></tr>`).join('');
    const total = [['總損益（含未平倉）', app.pnl(s.net)], ['報酬率', pct(s.roi)], ['最大回撤', `${m(s.maxdd)}（${pct(s.maxddPct)}）`], ['最長連虧', `${s.maxStreak} 筆`], ['手續費合計', m(s.fee)], ['期交稅合計', m(s.tax)]]
      .map(([k, v]) => `<tr><td>${k}</td><td colspan="3">${v}</td></tr>`).join('');
    this._html('stats-table', `<table><thead><tr><th></th><th>全部</th><th>做多</th><th>做空</th></tr></thead><tbody>${total}${rows}</tbody></table>`);
    const curve = this.broker.s.curve, now = [this.broker.time, this.broker.account().equity], key = `${curve.length}|${now}`;
    if (key === this.equityKey) return;
    const fit = this.equityKey === null || curve.length !== this.equityCount;
    this.equityKey = key; this.equityCount = curve.length;
    const points = new Map([...curve, now].map(([t, v]) => [t, Math.round(v)]));
    this.equityLine.setData([...points].map(([time, value]) => ({ time, value })));
    if (fit) this.equityChart.timeScale().fitContent();
  }

  csv() {
    const { app, broker: b, tab } = this, names = TXCORE.PRODUCTS, time = (t) => app.time(t);
    const sets = {
      orders: [['編號', '時間', '商品', '買賣', '種類', '條件', '口數', '委託價', '成交價', '狀態', '原因'], b.s.orders.map((o) => [o.id, time(o.time), names[o.product].name, o.side > 0 ? '買' : '賣', TXCORE.TYPES[o.type], o.tif, o.qty, o.price ?? '', o.fill ?? '', o.status, o.reason])],
      fills: [['時間', '商品', '買賣', '口數', '成交價', '手續費', '期交稅', '平倉淨損益', '原因'], b.s.fills.map((f) => [time(f.time), names[f.product].name, f.side > 0 ? '買' : '賣', f.qty, f.price, f.fee, f.tax, f.net ?? '', f.reason])],
      trades: [['進場時間', '出場時間', '商品', '多空', '口數', '進場價', '出場價', '點數', '毛損益', '費用', '淨損益', '最大浮盈點', '最大浮虧點', '出場原因'], b.s.trades.map((t) => [time(t.t0), time(t.t1), names[t.product].name, t.side > 0 ? '多' : '空', t.qty, t.entry, t.exit, t.points, t.gross, t.cost, t.net, t.mfe, t.mae, t.reason])],
      days: [['交易日', '前日權益', '平倉損益', '手續費', '期交稅', '平倉筆數', '當日權益'], [...b.s.days, { ...b.s.today, end: b.account().equity }].map((d) => [app.time(d.day * 86400, 'D'), d.start, d.gross, d.fee, d.tax, d.trades, d.end])],
    };
    const [head, rows] = sets[tab];
    const text = [head, ...rows].map((r) => r.map((c) => `"${String(c).replace(/"/g, '""')}"`).join(',')).join('\r\n');
    const name = `台指期模擬_${{ orders: '委託', fills: '成交', trades: '平倉損益', days: '每日帳務' }[tab]}.csv`, file = '\ufeff' + text; // BOM：Excel 才會用 UTF-8 開
    if (window.replayHost) { window.replayHost.saveFile(name, file); return; } // 手機 App：網頁不能直接下載，交給 App 存檔
    const a = document.createElement('a');
    a.href = URL.createObjectURL(new Blob([file], { type: 'text/csv;charset=utf-8' }));
    a.download = name;
    a.click();
    setTimeout(() => URL.revokeObjectURL(a.href), 1000);
  }
}
