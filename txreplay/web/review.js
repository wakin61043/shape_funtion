/* 看匯入的交易明細：在 K 線圖上標出每筆的進出場位置，並在下方列表點選跳到那一筆。
   匯入的明細存成一筆獨立的紀錄（meta.review），不會動到任何一場模擬。讀檔與配對在 import.js。
   圖例：▲ 做多進場、▼ 做空進場、■ 出場；進出場之間的虛線，紅＝賺、綠＝賠。 */
class TradeReview {
  constructor(app) {
    this.app = app;
    this.pick = -1; // 列表裡選的那一筆
    this.items = [];
    this._attach();
    this.$('import').addEventListener('click', () => this.choose());
    this.$('n-import').addEventListener('click', () => this.choose());
    this.$('import-file').addEventListener('change', async (e) => {
      const [file] = e.target.files;
      e.target.value = ''; // 同一個檔案可以再選一次
      if (file) this.load(file.name, new Uint8Array(await file.arrayBuffer()));
    });
    this.$('desk').addEventListener('click', (e) => {
      if (!this.on) return;
      const row = e.target.closest('[data-trade]'), step = Number(e.target.dataset.go);
      if (row) this.select(Number(row.dataset.trade));
      if (step) this.select(Math.min(this.items.length - 1, Math.max(0, this.pick + step)));
    });
  }
  $(id) { return document.getElementById(id); }
  get data() { return this.app.meta && this.app.meta.review; }
  get on() { return !!this.data; }

  // ---- 選檔與讀檔 ----
  async choose() {
    this.app.pause();
    if (!window.replayHost) { this.$('import-file').click(); return; }
    const file = await window.replayHost.openFile(); // 手機 App：由 App 開選檔畫面，取消回傳 null
    if (file && file.error) this.fail(file.error); else if (file) this.load(file.name, file.bytes);
  }
  fail(message) {
    if (this.$('dlg-new').open) this.$('import-msg').textContent = message; else this.app.toast(message, true);
  }
  async load(name, bytes) {
    this.$('import-msg').textContent = '';
    try {
      const mkt = this.app.market(), data = TXIMPORT.match(await TXIMPORT.read(bytes), mkt), count = data.trades.length + data.opens.length;
      if (!count) throw new TXIMPORT.ImportError(`明細的日期都不在行情資料的範圍內（${this.app.range()}）`);
      const { outside, off, skipped, ...review } = data;
      await this.app.openReview(TXIMPORT.idOf(review), { ...review, file: name });
      const notes = [skipped && `${skipped} 列讀不懂，已略過`, outside && `${outside} 筆不在行情資料範圍內，沒有顯示`].filter(Boolean);
      this.app.toast(`已匯入 ${count} 筆${notes.length ? `（${notes.join('；')}）` : ''}`, notes.length > 0);
      if (off) this.app.toast(`有 ${off} 筆的價格和當時行情差超過 30 點，請確認時間、商品與合約月份`, true);
    } catch (err) {
      if (!(err instanceof TXIMPORT.ImportError)) { console.error(err); this.fail('匯入失敗，請確認檔案內容'); return; }
      this.fail(err.message);
    }
  }
  // 圖表停在最後一筆之後的下一個交易日收盤，看得到出場後的走勢；按播放可以再往後走
  static end(review, mkt) {
    const last = Math.max(...[...review.trades, ...review.opens].map((x) => x.t1 ?? x.t0)), list = mkt.sessions, i = TXIMPORT.barAt(mkt, last);
    let k = mkt.sess[i];
    const day = list[k].day;
    while (k + 1 < list.length && list[k].day === day) k++;
    const next = list[k].day;
    while (k + 1 < list.length && list[k + 1].day === next) k++;
    return mkt.t[list[k].b - 1];
  }

  // ---- 開啟與離開 ----
  open() { // 換一場時呼叫（在圖表開好之後）
    const root = document.documentElement, was = root.hasAttribute('data-review');
    root.toggleAttribute('data-review', this.on);
    if (window.replayHost && (this.on || was)) window.replayHost.review(this.on);
    this.$('tab-review').hidden = !this.on;
    const { desk } = this.app;
    if (this.on) desk.tab = 'review'; else if (desk.tab === 'review') desk.tab = 'pos';
    this.pick = -1;
    this.items = this.on ? [...this.data.trades, ...this.data.opens].map((x) => ({ ...x, entries: x.adds.length ? x.adds : [{ t: x.t0, price: x.entry, qty: x.qty }] })) : [];
    this.place();
    if (!this.on) return;
    this.select(0);
    setTimeout(() => { if (this.on) this.select(this.pick); }, 120); // 版面剛換過，圖表寬度變了，再對準一次
  }
  select(i) {
    const x = this.items[i];
    if (!x) return;
    this.pick = i;
    if (!this.app.chart.reveal(x.t0, x.t1 ?? x.t0)) this.app.toast('這一筆離現在太遠，這個週期載入不了，請改用 10 分 K', true);
    const list = () => this.$('desk').querySelector('.review-list'), top = list() ? list().scrollTop : 0;
    this.app.desk.table(true);
    if (list()) { list().scrollTop = top; list().querySelector('[aria-selected="true"]').scrollIntoView({ block: 'nearest' }); } // 重畫後留在原本捲到的地方
    this.repaint();
  }

  // ---- 列表 ----
  html() {
    const { app } = this, { trades, gross, file } = this.data, net = trades.reduce((n, t) => n + t.net, 0), wins = trades.filter((t) => t.net > 0).length;
    const esc = (s) => String(s).replace(/[&<>"]/g, (c) => `&#${c.charCodeAt(0)};`), side = (x) => `<span class="${x.side > 0 ? 'up' : 'down'}">${x.side > 0 ? '多' : '空'}</span>`;
    const head = ['編號', '<進場', '<出場', '<商品', '<多空', '口數', '進場價', '出場價', '點數', gross ? '損益（未扣費用）' : '淨損益', '<出場原因'];
    const rows = this.items.map((x, i) => {
      const done = x.t1 !== undefined;
      const cells = [i + 1, app.time(x.t0), done ? app.time(x.t1) : '未平倉', TXCORE.PRODUCTS[x.product].name, side(x), x.qty, app.price(x.entry) + (x.adds.length ? '<small class="muted"> 均價</small>' : ''), done ? app.price(x.exit) : '—', done ? app.pnl(x.points) : '—', done ? app.pnl(x.net) : '—', esc(x.reason || '')];
      return `<tr data-trade="${i}" aria-selected="${i === this.pick}">${cells.map((c, k) => `<td${head[k][0] === '<' ? ' class="l"' : ''}>${c}</td>`).join('')}</tr>`;
    });
    return `<div class="review-bar"><button class="btn small" type="button" data-go="-1"${this.pick <= 0 ? ' disabled' : ''}>◀ 上一筆</button><button class="btn small" type="button" data-go="1"${this.pick >= this.items.length - 1 ? ' disabled' : ''}>下一筆 ▶</button>`
      + `<span>${trades.length} 筆・勝率 ${trades.length ? Math.round((wins / trades.length) * 100) : 0}%・${gross ? '損益' : '淨損益'} ${app.pnl(net, 'b')} 元</span><span class="muted">▲ 做多進場　▼ 做空進場　■ 出場</span><span class="muted file">${esc(file)}</span></div>`
      + `<div class="review-list"><table><thead><tr>${head.map((h) => `<th${h[0] === '<' ? ' class="l"' : ''}>${h.replace('<', '')}</th>`).join('')}</tr></thead><tbody>${rows.join('')}</tbody></table></div>`;
  }

  // ---- 圖上的標記 ----
  place() { // 每個時間對到目前週期的第幾根 K；K 棒重新載入後要重算
    const { chart, engine } = this.app, s = chart.series;
    if (!s || !engine) return;
    const at = (sec) => {
      const i = TXIMPORT.barAt(engine.mkt, sec), key = i >= 0 ? s.key(i) : null;
      if (key === null || !s.length || key < s.t[0]) return null;
      let lo = 0, hi = s.length - 1;
      while (lo < hi) { const mid = (lo + hi) >> 1; if (s.t[mid] < key) lo = mid + 1; else hi = mid; }
      return s.t[lo] === key ? lo : null;
    };
    for (const x of this.items) {
      x.entries.forEach((e) => { e.at = at(e.t); });
      x.exitAt = x.t1 === undefined ? null : at(x.t1);
    }
    this.repaint();
  }
  repaint() { if (this._update) this._update(); }
  _attach() {
    const renderer = { draw: (target) => { if (this.on) target.useMediaCoordinateSpace(({ context, mediaSize }) => this._paint(context, mediaSize)); } };
    this.app.chart.candles.attachPrimitive({
      attached: (p) => { this._update = p.requestUpdate; },
      detached: () => { this._update = null; },
      paneViews: () => [{ renderer: () => renderer, zOrder: () => 'top' }],
    });
  }
  _paint(ctx, size) {
    const view = this.app.chart, ts = view.chart.timeScale(), range = ts.getVisibleLogicalRange();
    if (!range) return;
    const c = (n) => view.color(n), up = c('--up'), down = c('--down'), panel = c('--panel'), ink = c('--text'), halo = c('--bg');
    const x = (i) => ts.logicalToCoordinate(i), y = (p) => view.candles.priceToCoordinate(p), color = (t) => (t.net > 0 ? up : down);
    const seen = new Set(), marks = [];
    const line = (a, b, style, strong) => {
      for (const [w, stroke, dash] of [[strong ? 5 : 3.5, halo, []], [strong ? 2.5 : 1.5, style, [5, 3]]]) {
        ctx.beginPath(); ctx.setLineDash(dash); ctx.lineWidth = w; ctx.strokeStyle = stroke; ctx.moveTo(...a); ctx.lineTo(...b); ctx.stroke();
      }
      ctx.setLineDash([]);
    };
    const order = this.items.map((_, i) => i).filter((i) => i !== this.pick);
    if (this.pick >= 0) order.push(this.pick); // 選到的畫在最上面
    for (const i of order) {
      const t = this.items[i], on = i === this.pick, all = [...t.entries.map((e) => e.at), t.exitAt].filter((v) => v !== null);
      if (!all.length || Math.max(...all) < range.from - 1 || Math.min(...all) > range.to + 1) continue;
      const exit = t.exitAt === null ? null : [x(t.exitAt), y(t.exit)];
      for (const e of t.entries) {
        if (e.at === null) continue;
        const p = [x(e.at), y(e.price)];
        if (p.includes(null)) continue;
        if (exit && !exit.includes(null)) line(p, exit, color(t), on);
        marks.push({ kind: t.side > 0 ? 'long' : 'short', p, on, i, text: `#${i + 1} ${t.side > 0 ? '多' : '空'}${e.qty}口 ${this.app.price(e.price)}`, fill: t.side > 0 ? up : down, below: t.side > 0 });
      }
      if (exit && !exit.includes(null)) marks.push({ kind: 'exit', p: exit, on, i, text: `#${i + 1} 出 ${this.app.price(t.exit)}（${t.points > 0 ? '+' : ''}${this.app.price(t.points)}）`, fill: color(t), below: t.side < 0 });
    }
    for (const m of marks) {
      const [px, py] = m.p, key = `${m.kind}|${px}|${py}`;
      if (seen.has(key) && !m.on) continue; // 分批出場的進場點是同一個
      seen.add(key);
      const r = m.on ? 7 : 5.5;
      ctx.beginPath();
      if (m.kind === 'exit') ctx.rect(px - r * 0.8, py - r * 0.8, r * 1.6, r * 1.6);
      else { const d = m.kind === 'long' ? 1 : -1; ctx.moveTo(px, py); ctx.lineTo(px - r, py + d * r * 1.7); ctx.lineTo(px + r, py + d * r * 1.7); ctx.closePath(); } // 尖端就是成交價
      ctx.fillStyle = m.fill; ctx.fill(); ctx.lineWidth = m.on ? 2 : 1.2; ctx.strokeStyle = m.on ? ink : halo; ctx.stroke();
    }
    // 文字：選到的一定顯示，其他的放得下才顯示
    const boxes = [];
    ctx.font = '12px "Microsoft JhengHei", "Noto Sans TC", "Noto Sans CJK TC", sans-serif'; ctx.textBaseline = 'middle';
    for (const m of [...marks].reverse()) {
      const w = ctx.measureText(m.text).width + 8, h = 17, gap = m.kind === 'exit' ? 9 : 16;
      const left = Math.min(size.width - w - 2, Math.max(2, m.p[0] - w / 2));
      let top = m.below ? m.p[1] + gap : m.p[1] - gap - h;
      const clash = () => boxes.some((b) => left < b[0] + b[2] && b[0] < left + w && top < b[1] + h && b[1] < top + h);
      for (let k = 0; m.on && k < 6 && clash(); k++) top += (m.below ? 1 : -1) * (h + 1);
      if (!m.on && (clash() || m.p[0] < 0 || m.p[0] > size.width)) continue;
      boxes.push([left, top, w]);
      ctx.fillStyle = panel; ctx.globalAlpha = m.on ? 1 : 0.8; ctx.fillRect(left, top, w, h); ctx.globalAlpha = 1;
      ctx.lineWidth = m.on ? 1.5 : 0.8; ctx.strokeStyle = m.fill; ctx.strokeRect(left, top, w, h);
      ctx.fillStyle = ink; ctx.fillText(m.text, left + 4, top + h / 2 + 0.5);
    }
  }
}
