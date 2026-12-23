/* 台指期模擬下單：下單匣的第一頁，加上圖上的部位、委託價格線與成交箭頭。
   撮合、部位與損益都在程式端（paper.py），關掉畫面也會繼續；這裡只負責顯示與送出操作。不會送出真實委託。 */
(() => {
  const tx = window.txchart;
  const { candles, LWC } = tx;
  const root = document.getElementById('ob-paper');
  const money = (n) => (n == null ? '—' : Math.round(n).toLocaleString('en-US'));
  const signed = (n) => (n > 0 ? '+' : '') + money(n);
  const price = (n) => (n == null ? '—' : Number(n).toLocaleString('en-US', { maximumFractionDigits: 2 }));
  const cls = (n) => (n > 0 ? 'up' : n < 0 ? 'down' : '');
  const TYPES = { market: '市價', limit: '限價', stop: '觸價' };
  const HINTS = {
    market: '用目前五檔立刻成交。',
    limit: '價格到了才成交，當盤有效，收盤自動取消。',
    stop: '成交價碰到這個價格後，用市價成交，當盤有效。',
  };

  root.innerHTML = `
    <p class="pp-note">虛擬資金，不會送出真實委託。<span id="pp-other"></span></p>
    <dl class="pp-acct">
      <div class="main"><dt>權益數</dt><dd id="pp-equity">—</dd></div>
      <div><dt>可用</dt><dd id="pp-avail">—</dd></div>
      <div><dt>已實現</dt><dd id="pp-real">—</dd></div>
    </dl>
    <section class="pp-sec">
      <h3>部位</h3>
      <div id="pp-flat" class="pp-note">目前沒有部位</div>
      <div id="pp-pos" hidden>
        <div class="pp-pos"><b id="pp-pos-text"></b><span id="pp-pnl" class="pnl"></span></div>
        <p id="pp-risk" class="pp-note"></p>
        <form id="pp-protect" class="pp-row three">
          <label>停利價<input id="pp-tp" type="number" inputmode="numeric" step="1" min="1" placeholder="不設"></label>
          <label>停損價<input id="pp-sl" type="number" inputmode="numeric" step="1" min="1" placeholder="不設"></label>
          <button class="pp-btn" type="submit">設定</button>
        </form>
        <button id="pp-close" class="pp-btn wide-btn" type="button">市價平倉</button>
      </div>
    </section>
    <section class="pp-sec">
      <h3>下單・台指期 <span id="pp-last"></span></h3>
      <div class="pp-seg" id="pp-product" role="group" aria-label="大小台"></div>
      <div class="pp-seg" id="pp-type" role="group" aria-label="委託種類"></div>
      <div class="pp-row">
        <label>口數<span class="pp-qty"><button type="button" data-step="-1" aria-label="減一口">−</button><input id="pp-qty" type="number" inputmode="numeric" step="1" min="1" max="100" value="1"><button type="button" data-step="1" aria-label="加一口">＋</button></span></label>
        <label id="pp-price-box">價格<input id="pp-price" type="number" inputmode="numeric" step="1" min="1"></label>
      </div>
      <div class="pp-row">
        <label>停利點數<input id="pp-tp-pts" type="number" inputmode="numeric" step="1" min="1" placeholder="不設"></label>
        <label>停損點數<input id="pp-sl-pts" type="number" inputmode="numeric" step="1" min="1" placeholder="不設"></label>
      </div>
      <div class="pp-go"><button class="buy" type="button" data-side="buy">買進</button><button class="sell" type="button" data-side="sell">賣出</button></div>
      <p id="pp-hint" class="pp-note"></p>
    </section>
    <section class="pp-sec"><h3>掛單中</h3><ul id="pp-orders" class="pp-list"></ul></section>
    <section class="pp-sec"><h3>成交紀錄 <span id="pp-stats"></span></h3><ul id="pp-fills" class="pp-list"></ul></section>
    <section class="pp-sec">
      <details>
        <summary>帳戶設定</summary>
        <form id="pp-config">
          <div class="pp-row">
            <label><span id="pp-fee-label">手續費</span><input id="pp-fee" type="number" inputmode="numeric" step="1" min="0"></label>
            <label>大台原始保證金<input id="pp-margin" type="number" inputmode="numeric" step="1" min="1"></label>
          </div>
          <button class="pp-btn wide-btn" type="submit">儲存設定</button>
        </form>
        <p class="pp-note" style="margin-top:8px">小台保證金為大台的 1/4、微台 1/20。期交稅十萬分之二，自動計算。</p>
        <label>本金<input id="pp-capital" type="number" inputmode="numeric" step="1" min="1"></label>
        <button id="pp-reset" class="pp-btn wide-btn" type="button" style="margin-top:8px">用這個本金重新開始</button>
      </details>
    </section>
    <p id="pp-msg" class="pp-msg" role="status"></p>`;
  const $ = (id) => document.getElementById(id);

  let state = null;
  let type = 'market';

  // ---- 送出 ---------------------------------------------------------------
  function say(text, error = false) {
    $('pp-msg').textContent = text;
    $('pp-msg').classList.toggle('err', error);
  }
  let busy = false;
  async function send(action, body = {}) {
    if (busy) return false; // 連點兩下不要下成兩筆
    busy = true;
    root.querySelectorAll('.pp-go button, #pp-close').forEach((b) => { b.disabled = true; });
    try {
      const res = await fetch('/api/paper/' + action, {
        method: 'POST', headers: { 'Content-Type': 'application/json' }, body: JSON.stringify(body),
      });
      const data = await res.json();
      if (!res.ok) { say(data.error || '沒有成功，請再試一次', true); return false; }
      apply(data);
      return true;
    } catch (_) {
      say('連不到看盤程式，這個動作可能沒有成功', true);
      return false;
    } finally {
      busy = false;
      root.querySelectorAll('.pp-go button, #pp-close').forEach((b) => { b.disabled = false; });
    }
  }
  const val = (id) => $(id).value.trim() || null;

  root.querySelector('.pp-go').addEventListener('click', async (e) => {
    const side = e.target.dataset && e.target.dataset.side;
    if (!side) return;
    const before = state ? state.orders.length : 0;
    const ok = await send('order', {
      side, type, qty: val('pp-qty'), price: type === 'market' ? null : val('pp-price'),
      tp_pts: val('pp-tp-pts'), sl_pts: val('pp-sl-pts'),
    });
    if (!ok) return;
    const f = state.fills[0];
    say(state.orders.length > before ? '已掛單，等價格到' : f && f.price ? `已成交：${f.side > 0 ? '買進' : '賣出'} ${f.qty} 口 ${price(f.price)}` : f ? f.note : '');
  });
  root.querySelector('.pp-qty').addEventListener('click', (e) => {
    const step = Number(e.target.dataset.step);
    if (!step) return;
    e.preventDefault();
    $('pp-qty').value = Math.min(100, Math.max(1, (Number($('pp-qty').value) || 1) + step));
  });
  $('pp-close').addEventListener('click', async () => {
    if (await send('close')) say(`已平倉：${price(state.fills[0].price)}，損益 ${signed(state.fills[0].pnl)} 元`);
  });
  $('pp-protect').addEventListener('submit', async (e) => {
    e.preventDefault();
    if (await send('protect', { tp: val('pp-tp'), sl: val('pp-sl') })) say('停利、停損已更新');
  });
  $('pp-orders').addEventListener('click', (e) => {
    if (e.target.dataset.id) send('cancel', { id: Number(e.target.dataset.id) }).then((ok) => ok && say('委託已取消'));
  });
  $('pp-config').addEventListener('submit', async (e) => {
    e.preventDefault();
    if (await send('config', { fee: val('pp-fee'), margin: val('pp-margin') })) say('帳戶設定已儲存');
  });
  // 重新開始會清掉紀錄：要按兩次
  let armed = null;
  const disarm = () => {
    clearTimeout(armed);
    armed = null;
    $('pp-reset').textContent = '用這個本金重新開始';
    $('pp-reset').classList.remove('warn');
  };
  $('pp-reset').addEventListener('click', async () => {
    if (!armed) {
      $('pp-reset').textContent = '再按一次：清除部位與所有紀錄';
      $('pp-reset').classList.add('warn');
      armed = setTimeout(disarm, 4000);
      return;
    }
    disarm();
    if (await send('reset', { capital: val('pp-capital') })) say('模擬帳戶已重新開始');
  });

  // ---- 顯示 ---------------------------------------------------------------
  function segment(box, items, current, onPick, disabled = false) {
    box.replaceChildren(...Object.entries(items).map(([key, label]) => {
      const b = document.createElement('button');
      b.type = 'button';
      b.textContent = label;
      b.disabled = disabled && key !== current;
      b.setAttribute('aria-pressed', String(key === current));
      b.addEventListener('click', () => key !== current && onPick(key));
      return b;
    }));
  }
  function setType(next) {
    type = next;
    segment($('pp-type'), TYPES, type, setType);
    $('pp-price-box').style.visibility = type === 'market' ? 'hidden' : '';
    if (type !== 'market' && !$('pp-price').value && state && state.last) $('pp-price').value = Math.round(state.last);
    $('pp-hint').textContent = HINTS[type];
  }
  const when = (iso) => iso.slice(5, 16).replace('-', '/').replace('T', ' ');

  // 只跟價格有關的數字（每半秒更新）
  function renderMark() {
    const s = state;
    $('pp-equity').textContent = money(s.equity);
    $('pp-avail').textContent = money(s.available);
    $('pp-last').textContent = price(s.last);
    if (!s.position) return;
    $('pp-pnl').textContent = signed(s.unrealized) + ' 元';
    $('pp-pnl').className = 'pnl ' + cls(s.unrealized);
    $('pp-risk').textContent = `保證金 ${money(s.used)} 元・風險指標 ${s.risk}%（低於 25% 強制平倉）`;
  }
  // 使用者可能正在改的欄位：程式端的值真的變了才覆蓋
  const shown = {};
  function fill(id, value) {
    const v = value == null ? '' : String(value);
    if (shown[id] === v) return;
    shown[id] = v;
    $(id).value = v;
  }
  function render() {
    const s = state, p = s.position;
    $('pp-real').textContent = signed(s.realized);
    $('pp-real').className = cls(s.realized);
    $('pp-flat').hidden = !!p;
    $('pp-pos').hidden = !p;
    if (p) {
      $('pp-pos-text').textContent = `${s.products[s.product]} ${p.side > 0 ? '多' : '空'} ${p.qty} 口 @ ${price(p.avg)}`;
      $('pp-pos-text').className = p.side > 0 ? 'up' : 'down';
    }
    if (!p) delete shown['pp-tp'], delete shown['pp-sl']; // 平倉後，沒送出的輸入不要留到下一個部位
    fill('pp-tp', p && p.tp);
    fill('pp-sl', p && p.sl);
    fill('pp-fee', s.fee);
    fill('pp-margin', s.margin);
    fill('pp-capital', s.capital);
    $('pp-fee-label').textContent = `${s.products[s.product]}手續費（每口單邊）`;
    segment($('pp-product'), s.products, s.product, (product) => send('config', { product }), !!(p || s.orders.length));
    $('pp-product').title = p || s.orders.length ? '有部位或掛單時不能切換' : '';

    $('pp-orders').innerHTML = s.orders.length ? s.orders.map((o) => {
      const extra = [o.tp_pts && `停利 ${o.tp_pts} 點`, o.sl_pts && `停損 ${o.sl_pts} 點`, !o.session && '下一盤生效'].filter(Boolean).join('・');
      return `<li><span><b class="${cls(o.side)}">${o.side > 0 ? '買進' : '賣出'}</b> ${o.qty} 口 ${TYPES[o.type]} ${price(o.price)}` +
        `${extra ? `<small>${extra}</small>` : ''}</span><button class="pp-btn" type="button" data-id="${o.id}">取消</button></li>`;
    }).join('') : '<li class="pp-note">沒有掛單</li>';

    const st = s.stats;
    $('pp-stats').textContent = st.count
      ? `${st.count} 筆・勝率 ${st.win_rate}%${st.profit_factor == null ? '' : `・獲利因子 ${st.profit_factor}`}` : '';
    $('pp-fills').innerHTML = s.fills.length ? s.fills.map((f) => (f.note
      ? `<li><span>${f.note}<small>${when(f.time)}</small></span></li>`
      : `<li><span><b class="${cls(f.side)}">${f.side > 0 ? '買' : '賣'}</b> ${s.products[f.product]} ${f.qty} 口<small>${when(f.time)}・${f.reason}</small></span>` +
        `<span class="r">${price(f.price)}${f.pnl == null ? '' : `<small class="${cls(f.pnl)}">${signed(f.pnl)} 元</small>`}</span></li>`)).join('')
      : '<li class="pp-note">還沒有成交</li>';
    renderMark();
    drawLines();
    drawFills();
  }
  function apply(s) { state = s; render(); }

  // ---- 圖上標示（只在看台指期時） -----------------------------------------
  const onTx = () => tx.symbolId === tx.DEFAULT_SYMBOL;
  let lines = [];
  function drawLines() {
    lines.forEach((l) => candles.removePriceLine(l));
    lines = [];
    if (!state || !onTx()) return;
    const add = (value, color, title, style = LWC.LineStyle.Dashed) => lines.push(candles.createPriceLine({
      price: value, color, title, lineWidth: 1, lineStyle: style, axisLabelVisible: true,
    }));
    const p = state.position;
    if (p) {
      add(p.avg, tx.color('--accent'), `模擬${p.side > 0 ? '多' : '空'} ${p.qty}`, LWC.LineStyle.Solid);
      if (p.tp != null) add(p.tp, tx.color('--up'), '停利');
      if (p.sl != null) add(p.sl, tx.color('--down'), '停損');
    }
    state.orders.forEach((o) => add(o.price, tx.color('--muted'), `${o.side > 0 ? '買' : '賣'} ${o.qty} ${TYPES[o.type]}`));
  }

  const markers = LWC.createSeriesMarkers(candles, []);
  function drawFills() {
    const times = tx.chartTimes;
    if (!state || !onTx() || !times.length || typeof tx.chartTf !== 'number') { markers.setMarkers([]); return; } // 日週月 K 不標
    const out = [];
    for (const f of state.fills) {
      if (f.note) continue;
      const t = Math.floor(Date.parse(f.time) / 1000) + 8 * 3600; // 與 K 棒相同：台北時間當 UTC
      if (t < times[0]) continue;
      let lo = 0, hi = times.length - 1; // 最後一根不晚於 t 的 K
      while (lo < hi) { const mid = (lo + hi + 1) >> 1; if (times[mid] <= t) lo = mid; else hi = mid - 1; }
      out.push({
        time: times[lo], position: f.side > 0 ? 'belowBar' : 'aboveBar', shape: f.side > 0 ? 'arrowUp' : 'arrowDown',
        color: tx.color(f.side > 0 ? '--up' : '--down'), text: `模擬${f.side > 0 ? '買' : '賣'}${f.qty}`,
      });
    }
    markers.setMarkers(out.sort((a, b) => a.time - b.time));
  }
  function symbolChanged() {
    $('pp-other').textContent = onTx() ? '' : '這裡固定是台指期，不是圖上的商品。';
    drawLines();
    drawFills();
  }
  tx.onReload.push(drawFills);
  tx.onTheme.push(() => { drawLines(); drawFills(); });
  tx.onSymbol.push(symbolChanged);

  // ---- 資料 ---------------------------------------------------------------
  async function load() {
    try {
      const res = await fetch('/api/paper');
      if (res.ok) apply(await res.json());
    } catch (_) {}
  }
  function listen(es) {
    es.addEventListener('paper', (e) => apply(JSON.parse(e.data)));
    es.addEventListener('paper_mark', (e) => {
      if (!state) return;
      Object.assign(state, JSON.parse(e.data));
      renderMark();
    });
    es.addEventListener('open', load); // 重新連線後補齊
  }
  const others = tx.onStream; // 五檔／成交明細也掛在同一條推送上
  tx.onStream = (es) => { if (others) others(es); listen(es); };
  if (tx.stream) listen(tx.stream);

  setType('market');
  symbolChanged();
  load();
})();
