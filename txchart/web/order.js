/* 下單匣：分成「台指期模擬」（paper.js）與「00631L 試算」兩頁。這裡管開關、分頁，以及 00631L 試算：選做多／做空、輸入價格與張數，顯示總金額、2% 停利價、1% 停損價（計算在程式端 /api/order/quote）。不會下單。 */
(() => {
  const $ = (id) => document.getElementById(id);
  const fmt = (n) => Math.round(n).toLocaleString('en-US');
  const box = $('orderbox'), openBtn = $('ob-open');

  function setOpen(open) {
    if (open && !$('panel').hidden) $('panel-close').click(); // 和分析設定共用右側，一次只開一個
    box.hidden = !open;
    openBtn.setAttribute('aria-expanded', String(open));
    $('chart-wrap').classList.toggle('with-order', open);
    if (open && !$('ob-calc').hidden) $('ob-price').focus();
  }
  const tabs = { paper: $('ob-tab-paper'), calc: $('ob-tab-calc') };
  function showTab(name) {
    for (const [key, btn] of Object.entries(tabs)) {
      btn.setAttribute('aria-selected', String(key === name));
      $('ob-' + key).hidden = key !== name;
    }
  }
  Object.entries(tabs).forEach(([key, btn]) => btn.addEventListener('click', () => showTab(key)));
  openBtn.addEventListener('click', () => setOpen(box.hidden));
  $('ob-close').addEventListener('click', () => setOpen(false));
  $('gear').addEventListener('click', () => { if (!box.hidden) setOpen(false); });
  document.addEventListener('keydown', (e) => { if (e.key === 'Escape' && !box.hidden) setOpen(false); });

  function clear() {
    ['ob-total', 'ob-tp', 'ob-sl'].forEach((id) => { $(id).textContent = '—'; });
    ['ob-tp-sub', 'ob-sl-sub'].forEach((id) => { $(id).textContent = ''; });
  }
  let timer = null, seq = 0;
  async function update() {
    const price = $('ob-price').value, lots = $('ob-lots').value;
    const side = (document.querySelector('input[name="ob-side"]:checked') || {}).value || 'long';
    $('ob-msg').textContent = '';
    if (!(Number(price) > 0) || !(Number(lots) >= 1)) { clear(); return; }
    const mine = ++seq;
    try {
      const res = await fetch(`/api/order/quote?price=${encodeURIComponent(price)}&lots=${encodeURIComponent(lots)}&side=${side}`);
      const q = await res.json();
      if (mine !== seq) return;
      if (!res.ok) { clear(); $('ob-msg').textContent = q.error || '計算失敗'; return; }
      $('ob-total').textContent = fmt(q.total) + ' 元';
      $('ob-tp').textContent = q.tp.toFixed(2);
      $('ob-tp-sub').textContent = `淨賺 ${fmt(q.tp_net)} 元`;
      $('ob-sl').textContent = q.sl.toFixed(2);
      $('ob-sl-sub').textContent = `虧損 ${fmt(q.sl_loss)} 元`;
    } catch (_) { if (mine === seq) { clear(); $('ob-msg').textContent = '連不到看盤程式'; } }
  }
  ['ob-price', 'ob-lots'].forEach((id) => $(id).addEventListener('input', () => { clearTimeout(timer); timer = setTimeout(update, 120); }));
  document.querySelectorAll('input[name="ob-side"]').forEach((e) => e.addEventListener('change', update));
})();
