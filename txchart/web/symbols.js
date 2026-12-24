/* 商品搜尋：按左上角商品名稱（或 / 鍵）打開，輸入代碼或名稱，選了就切換整個畫面。
   範圍是富果行情 API 有的股票、ETF、指數、期貨、選擇權、權證；最近看過的記在這台裝置。 */
(() => {
  const tx = window.txchart;
  const $ = (id) => document.getElementById(id);
  const dlg = $('symdlg'), input = $('sym-q'), list = $('sym-list'), msg = $('sym-msg'), kindsEl = $('sym-kinds');
  const KINDS = [['', '全部'], ['stock', '股票'], ['etf', 'ETF'], ['index', '指數'], ['future', '期貨'], ['option', '選擇權'], ['warrant', '權證']];
  const RECENT_KEY = 'txchart-recent', MAX_RECENT = 8;

  let kind = '';
  let items = []; // 畫面上由上到下的商品
  let active = 0;
  let seq = 0;
  let timer = null;
  let busy = false;

  let recent = [];
  try { recent = JSON.parse(localStorage.getItem(RECENT_KEY) || '[]').filter((x) => x && x.id); } catch (_) {}
  function remember(it) {
    recent = [it, ...recent.filter((x) => x.id !== it.id)].slice(0, MAX_RECENT);
    try { localStorage.setItem(RECENT_KEY, JSON.stringify(recent)); } catch (_) {}
  }

  function say(text, isError = false) {
    msg.textContent = text;
    msg.classList.toggle('err', isError);
  }

  for (const [key, label] of KINDS) {
    const b = Object.assign(document.createElement('button'), { type: 'button', textContent: label });
    b.setAttribute('aria-pressed', String(key === kind));
    b.addEventListener('click', () => {
      kind = key;
      [...kindsEl.children].forEach((x) => x.setAttribute('aria-pressed', String(x === b)));
      search();
    });
    kindsEl.append(b);
  }

  function row(it, i) {
    const el = document.createElement('div');
    el.className = 'sym-item' + (it.id === tx.symbolId ? ' now' : '');
    el.id = `sym-${i}`;
    el.setAttribute('role', 'option');
    for (const [tag, cls, text] of [['b', '', it.symbol], ['span', 'nm', it.name], ['span', 'nt', `${it.kind_label}・${it.note}`]]) {
      el.append(Object.assign(document.createElement(tag), { className: cls, textContent: text }));
    }
    el.addEventListener('click', () => choose(it));
    el.addEventListener('pointermove', () => { if (active !== i) mark(i, false); });
    return el;
  }
  function render(groups) {
    list.replaceChildren();
    items = [];
    for (const [title, rows] of groups) {
      if (!rows.length) continue;
      if (title) list.append(Object.assign(document.createElement('h3'), { textContent: title }));
      for (const it of rows) list.append(row(it, items.push(it) - 1));
    }
    mark(0);
  }
  function mark(i, scroll = true) {
    active = Math.min(Math.max(i, 0), items.length - 1);
    list.querySelectorAll('.sym-item').forEach((el, k) => el.setAttribute('aria-selected', String(k === active)));
    if (active >= 0) input.setAttribute('aria-activedescendant', `sym-${active}`);
    else input.removeAttribute('aria-activedescendant');
    if (scroll) $(`sym-${active}`)?.scrollIntoView({ block: 'nearest' });
  }

  async function search() {
    clearTimeout(timer);
    const my = ++seq, q = input.value.trim();
    let d;
    try {
      const res = await fetch(`/api/search?q=${encodeURIComponent(q)}&kind=${kind}`);
      if (!res.ok) throw new Error();
      d = await res.json();
    } catch (_) {
      if (my === seq) say('與程式斷線，無法搜尋', true);
      return;
    }
    if (my !== seq || !dlg.open) return;
    const recents = !q && !kind ? recent : [];
    const rest = d.items.filter((it) => !recents.some((r) => r.id === it.id));
    render([['最近看過', recents], [recents.length ? '常用' : '', rest]]);
    if (!d.ready) {
      say(d.loading ? '第一次使用，正在下載商品清單…' : '商品清單下載失敗，稍後會再試', !d.loading);
      timer = setTimeout(search, d.loading ? 1500 : 15000);
    } else if (!items.length) {
      const lost = kind ? d.failed.filter((f) => f === KINDS.find((k) => k[0] === (kind === 'etf' ? 'stock' : kind))[1]) : d.failed;
      say(lost.length ? `找不到。${lost.join('、')}清單沒有下載完整（富果暫時沒有資料，或方案沒有權限），稍後會自動再試`
        : d.loading ? '找不到，商品清單正在更新，請稍候' : '找不到符合的商品');
      if (d.loading) timer = setTimeout(search, 3000);
    } else say(d.total > d.items.length ? `共 ${d.total.toLocaleString('en-US')} 項，顯示前 ${d.items.length} 項，可以再多打幾個字` : kind === 'warrant' ? '權證沒有歷史 K 線，只有當天走勢' : '');
  }

  async function choose(it) {
    if (!it || busy) return;
    busy = true;
    say(`切換到 ${it.symbol}…`);
    const error = await tx.selectSymbol(it.id, () => dlg.close());
    busy = false;
    if (error) { say(error, true); return; }
    remember(it);
  }

  function open() {
    if (dlg.open) return;
    input.value = '';
    say('');
    dlg.showModal();
    input.focus();
    search();
  }
  $('sym-open').addEventListener('click', open);
  $('sym-close').addEventListener('click', () => dlg.close());
  dlg.addEventListener('click', (e) => { if (e.target === dlg) dlg.close(); }); // 點到外面
  dlg.addEventListener('close', () => { clearTimeout(timer); seq++; });
  input.addEventListener('input', () => { clearTimeout(timer); timer = setTimeout(search, 150); });
  dlg.addEventListener('keydown', (e) => {
    if (e.isComposing) return; // 注音選字中的 Enter、方向鍵
    if (e.key === 'ArrowDown') mark(active + 1);
    else if (e.key === 'ArrowUp') mark(active - 1);
    else if (e.key === 'Enter' && e.target === input) choose(items[active]);
    else return;
    e.preventDefault();
  });
  document.addEventListener('keydown', (e) => {
    if (e.key !== '/' || e.ctrlKey || e.metaKey || e.altKey || dlg.open || /^(INPUT|SELECT|TEXTAREA)$/.test(e.target.tagName)) return;
    e.preventDefault();
    open();
  });
})();
