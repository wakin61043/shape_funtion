/* 下單匣：00631L 當沖紀律。所有計算與把關都在程式端（/api/order/...），這裡只負責顯示與輸入，不會下單。 */
(() => {
  const $ = (id) => document.getElementById(id);
  const esc = (s) => String(s ?? '').replace(/[&<>"']/g, (c) => ({ '&': '&amp;', '<': '&lt;', '>': '&gt;', '"': '&quot;', "'": '&#39;' }[c]));
  const fmt = (n) => Math.round(Math.abs(n)).toLocaleString('en-US');
  const sg = (n) => (n > 0 ? '+' : n < 0 ? '−' : '') + fmt(n);
  const px = (c) => (c / 100).toFixed(2);
  const pct = (v) => (v == null ? '—' : (v * 100).toFixed(0) + '%');
  const rf = (v) => (v == null ? '—' : (v < 0 ? '−' : '') + Math.abs(v).toFixed(2));
  const radio = (name) => (document.querySelector(`input[name="${name}"]:checked`) || {}).value;
  const taipei = () => new Date(Date.now() + 8 * 3600e3); // 用 UTC 取值即為台北時間
  const nowMin = () => { const d = taipei(); return d.getUTCHours() * 60 + d.getUTCMinutes() + d.getUTCSeconds() / 60; };
  const hmNow = () => taipei().toISOString().slice(11, 16);
  const toMin = (s) => { const [h, m] = String(s).split(':').map(Number); return h * 60 + m; };

  async function api(path, data) {
    const opt = data === undefined ? {} : { method: 'POST', headers: { 'Content-Type': 'application/json' }, body: JSON.stringify(data) };
    const res = await fetch('/api/order/' + path, opt);
    const json = await res.json().catch(() => ({}));
    if (!res.ok) throw new Error(json.error || `程式回應錯誤 ${res.status}`);
    return json;
  }
  function say(id, text, err = false) { const el = $(id); el.textContent = text; el.classList.toggle('err', err); }

  let S = null; // /api/order/state 最新結果
  let G = null; // /api/order/plan 最新結果
  let ready = false;
  const manual = {}; // 自我確認的勾選狀態

  // ---- 抽屜與分頁 -----------------------------------------------------------
  const box = $('orderbox'), openBtn = $('ob-open');
  function setOpen(open) {
    if (open && !$('panel').hidden) $('panel-close').click(); // 和分析設定共用右側，一次只開一個
    box.hidden = !open;
    openBtn.setAttribute('aria-expanded', String(open));
    $('chart-wrap').classList.toggle('with-order', open);
    if (open) { refresh(); }
  }
  openBtn.addEventListener('click', () => setOpen(box.hidden));
  $('ob-close').addEventListener('click', () => setOpen(false));
  $('gear').addEventListener('click', () => { if (!box.hidden) setOpen(false); });
  document.addEventListener('keydown', (e) => { if (e.key === 'Escape' && !box.hidden) setOpen(false); });

  const tabs = [...document.querySelectorAll('.ob-tabs button')];
  function showTab(k) {
    tabs.forEach((b) => b.setAttribute('aria-selected', String(b.dataset.tab === k)));
    document.querySelectorAll('.ob-pane').forEach((p) => { p.hidden = p.dataset.pane !== k; });
    if (k === 'log') loadJournal();
  }
  tabs.forEach((b) => b.addEventListener('click', () => showTab(b.dataset.tab)));

  // ---- 狀態 -----------------------------------------------------------------
  const NAMES = { ok: '可以交易', cool: '冷卻中', halt: '今天停止', sim: '只能模擬', wait: '尚未開始' };
  function stateText(c) {
    const left = c.until ? Math.max(1, Math.ceil(c.until - nowMin())) : 0;
    return NAMES[c.state] + (c.state === 'cool' ? ` ${left} 分` : '');
  }
  function clockText(c) {
    const n = nowMin(), a = toMin(c.no_new) - n, b = toMin(c.flat) - n;
    if (n < 545) return '09:00 開盤，第一根 5 分K 09:05 收完才算數';
    if (a > 0) return `距 ${c.no_new} 停止開新倉還有 ${Math.floor(a)} 分`;
    if (b > 0) return `已停止開新倉，${c.flat} 前全部出清（剩 ${Math.floor(b)} 分）`;
    return '今天交易時間結束，記得寫檢討';
  }
  function renderState() {
    const c = S.ctx, L = c.limits, cfg = S.cfg;
    openBtn.dataset.st = c.state;
    $('ob-ephemeral').hidden = !S.ephemeral;
    $('ob-chip').textContent = stateText(c);
    const m = (u, max) => Math.max(0, Math.min(100, max > 0 ? (u / max) * 100 : 0));
    const strip = (label, value, p) => `<div><span>${esc(label)}</span><b>${esc(value)}</b>${p == null ? '' : `<div class="ob-meter"><i class="${p >= 66 ? 'hot' : ''}" style="width:${p.toFixed(0)}%"></i></div>`}</div>`;
    const el = $('ob-state');
    el.className = 'ob-state ' + c.state;
    el.innerHTML = `<div class="big">${esc(stateText(c))}</div><div class="why">${esc(c.why)}</div>` +
      `<div class="clk">${esc(c.date)}（${esc(c.weekday)}）${c.settle ? '・結算日' : ''}・${esc(clockText(c))}</div><div class="ob-strips">` +
      strip('今日虧損額度（獲利不回補）', L ? `${fmt(c.day_loss)} / ${fmt(L.day)}` : '—', L ? m(c.day_loss, L.day) : null) +
      strip('今日筆數', `${c.trades_today} / ${cfg.max_trades}`, m(c.trades_today, cfg.max_trades)) +
      strip('連續虧損', `${c.consec} / 3`, m(c.consec, 3)) +
      strip('本週違規', `${c.week_viol} / 2`, m(c.week_viol, 2)) +
      strip('本週淨損益', L ? `${sg(c.week_net)}（上限 −${fmt(L.week)}）` : sg(c.week_net), L ? m(-c.week_net, L.week) : null) +
      strip('本月淨損益', L ? `${sg(c.month_net)}（上限 −${fmt(L.month)}）` : sg(c.month_net), L ? m(-c.month_net, L.month) : null) +
      strip('今天單筆風險預算', L ? `${fmt(L.trade * c.mult * c.pen)} 元${c.pen < 1 ? '（昨天違規，減半）' : ''}` : '—', null) +
      '</div>';
  }

  // ---- 第一次載入時建立選單 -------------------------------------------------
  const CFG = [
    ['capital', '本金基準（元）', 10000], ['cash', '可用交割現金（元）', 10000], ['discount', '手續費折數（例 0.28）', 0.01],
    ['min_fee', '單筆最低手續費', 1], ['risk_pct', '單筆風險（% 淨值）', 0.1], ['day_pct', '單日虧損上限（%）', 0.1],
    ['week_pct', '單週淨虧上限（%）', 0.5], ['month_pct', '單月淨虧上限（%）', 0.5], ['max_trades', '每日最多筆數', 1],
    ['loss_cool', '虧損後冷卻（分）', 1], ['cool2', '連虧 2 筆冷卻（分）', 1], ['stop_pct', '停損（% 進場價）', 0.1],
    ['tp_pct', '停利（% 進場價）', 0.1], ['slip', '滑價估計（檔）', 1], ['max_lots', '單筆張數上限（0 不設）', 1],
    ['no_new', '幾點後不開新倉', 'time'], ['flat', '幾點前全部出清', 'time'],
  ];
  function buildOnce() {
    $('ob-strategy').innerHTML = S.strategies.map((s) => `<option>${esc(s)}</option>`).join('');
    $('ob-regime').innerHTML = '<option value="">請選擇</option>' +
      Object.entries(S.regimes).map(([k, v]) => `<option value="${esc(k)}">${esc(v)}</option>`).join('');
    $('ob-xwhy').innerHTML = Object.entries(S.reasons).map(([k, v]) => `<option value="${esc(k)}">${esc(v)}</option>`).join('');
    $('ob-xviol').innerHTML = S.self_violations.map((v) => `<label class="ob-chk"><input type="checkbox" class="ob-xv" value="${esc(v)}">${esc(v)}</label>`).join('');
    $('ob-cfg').innerHTML = CFG.map(([k, label, step]) => `<label>${esc(label)}<input id="ob-cfg-${k}" ${step === 'time' ? 'type="time"' : `type="number" step="${step}" min="0"`}></label>`).join('');
    fillCfg();
    const d = S.day || {};
    if (d.equity) $('ob-eq').value = d.equity;
    if (d.regime) $('ob-regime').value = d.regime;
    $('ob-events').value = d.events || '';
    $('ob-levels').value = d.levels || '';
    $('ob-c1').checked = !!d.c1; $('ob-c2').checked = !!d.c2;
    $('ob-review').value = d.review || '';
  }
  function fillCfg() {
    CFG.forEach(([k]) => { const v = S.cfg[k]; $('ob-cfg-' + k).value = v == null ? '' : v; });
    $('ob-caplock').checked = !!S.cfg.cap_lock;
  }

  function renderPre() {
    const c = S.ctx, w = [];
    $('ob-eqhint').textContent = `參考：本金加累計實單損益 = ${fmt(S.equity_hint)}。請以券商帳上的數字為準。`;
    if (c.settle) w.push('今天是台指期結算日：13:00 後不開新倉，最後結算前價格容易被拉扯。');
    if (c.prev_viol) w.push('上一個交易日有違規，今天的單筆風險自動減半。');
    if (c.week_viol >= 2) w.push('本週已違規 2 次，剩下的交易日只能做模擬單。');
    if (S.cfg.discount == null) w.push('還沒設定手續費折數：到「規則」分頁填好，閘門才會放行。');
    $('ob-prewarn').innerHTML = w.map((t) => `<p class="ob-warn">${esc(t)}</p>`).join('');
    if (c.ready) say('ob-premsg', `今天的盤前已完成（風險 ×${c.mult}）`);
  }
  function renderRules() { $('ob-rules').innerHTML = S.rules.map((r) => `<li>${esc(r)}</li>`).join(''); }

  // ---- 下單閘門 -------------------------------------------------------------
  function gateReq() {
    return {
      mode: radio('ob-mode'), side: radio('ob-side'), strategy: $('ob-strategy').value,
      entry: $('ob-entry').value, signal: $('ob-signal').value, checks: { ...manual },
    };
  }
  let planTimer = null, planSeq = 0;
  function replan() { clearTimeout(planTimer); planTimer = setTimeout(plan, 150); }
  async function plan() {
    const seq = ++planSeq;
    try {
      const g = await api('plan', gateReq());
      if (seq === planSeq) { G = g; renderGate(); }
    } catch (e) { say('ob-msg', e.message, true); }
  }
  function renderGate() {
    const p = G.plan, cfg = S.cfg;
    $('ob-lots').textContent = p ? p.lots : '—';
    const v = $('ob-verdict');
    v.className = 'ob-verdict ' + (G.go ? 'go' : 'no');
    v.textContent = G.go ? (G.mode === 'sim' ? '可以下模擬單' : '可以下單') : '不能下單';
    $('ob-kv').innerHTML = p ? [
      ['停損價', `${px(p.stop)}（−${cfg.stop_pct}%）`], ['停利價', `${px(p.tp)}（+${cfg.tp_pct}%）`],
      ['觸發停損最壞虧損（含滑價與成本）', `${fmt(p.loss)} 元`], ['觸發停利淨利', p.lots ? `${sg(p.tp_net)} 元` : '—'],
      ['回本要走（含進出滑價）', p.lots ? `${p.be_ticks} 檔` : '—'], ['沖不掉時要準備的交割款', `${fmt(p.settle_cash)} 元`],
    ].map(([a, b]) => `<dt>${esc(a)}</dt><dd>${esc(b)}</dd>`).join('') : `<dt>${S.ctx.limits ? '輸入預計進場價後自動計算' : '先完成盤前設定'}</dt><dd></dd>`;
    const pt = p && p.parts;
    $('ob-budget').textContent = p ? `風險預算 ${fmt(p.budget)} 元 = 下列最小者：單筆 ${fmt(pt.trade)}（×${S.ctx.mult}${S.ctx.pen < 1 ? ' ×0.5 罰則' : ''}）、今日剩餘 ${fmt(pt.day)}、本週剩餘 ${fmt(pt.week)}、本月剩餘 ${fmt(pt.month)}` +
      (p.caps.length ? `。另受${p.caps.join('、')}限制` : '') + '。' + (G.go ? ` 成交後立刻在券商端掛停損 ${px(p.stop)}、停利 ${px(p.tp)}。` : '') : '';
    $('ob-auto').innerHTML = G.checks.map((c) => `<li class="${c.ok ? '' : 'bad'}"><span>${c.ok ? '✓' : '✗'}</span><span>${esc(c.label)}</span>${c.ok ? '' : `<span class="h">${esc(c.hint)}</span>`}</li>`).join('');
    const keys = G.manual.map((m) => m.key).join(',');
    const holder = $('ob-manual');
    if (holder.dataset.keys !== keys) {
      holder.dataset.keys = keys;
      holder.innerHTML = G.manual.map((m) => `<label class="ob-chk"><input type="checkbox" data-k="${esc(m.key)}"${manual[m.key] ? ' checked' : ''}>${esc(m.label)}</label>`).join('');
    }
    $('ob-enter').disabled = !G.go;
    $('ob-enter').textContent = G.mode === 'sim' ? '記錄模擬進場' : '記錄進場';
    if (p) { $('ob-fill').placeholder = $('ob-entry').value || ''; $('ob-fill-lots').placeholder = String(p.lots); }
  }
  $('ob-manual').addEventListener('change', (e) => { const k = e.target.dataset.k; if (k) { manual[k] = e.target.checked; replan(); } });
  ['ob-entry', 'ob-signal'].forEach((id) => $(id).addEventListener('input', replan));
  ['ob-strategy'].forEach((id) => $(id).addEventListener('change', replan));
  document.querySelectorAll('input[name="ob-mode"], input[name="ob-side"]').forEach((e) => e.addEventListener('change', replan));

  // 帶入最後一根已收完的台指期 5 分K（時間軸已加 8 小時，用 UTC 取值就是台北時間）
  $('ob-sigbar').addEventListener('click', async () => {
    try {
      const { bars } = await (await fetch('/api/bars?tf=5')).json();
      const nowSec = Date.now() / 1000 + 8 * 3600;
      const b = [...bars].reverse().find((x) => x.time + 300 <= nowSec) || bars[bars.length - 2];
      if (!b) return;
      const t = new Date(b.time * 1000).toISOString().slice(11, 16);
      $('ob-signal').value = `台指 5分K ${t} 開${b.open} 高${b.high} 低${b.low} 收${b.close}，`;
      $('ob-signal').focus();
      replan();
    } catch (_) { say('ob-msg', '讀不到台指 5 分K', true); }
  });

  let violArmed = false;
  async function enter(violation) {
    if (violation && !violArmed) {
      violArmed = true;
      $('ob-viol').textContent = '確定以違規補登？再按一次';
      setTimeout(() => { violArmed = false; $('ob-viol').textContent = '已在閘門外下單（違規補登）'; }, 5000);
      return;
    }
    violArmed = false;
    $('ob-viol').textContent = '已在閘門外下單（違規補登）';
    try {
      const fill = $('ob-fill').value || $('ob-entry').value;
      const lots = $('ob-fill-lots').value || (G && G.plan ? G.plan.lots : '');
      S = await api('enter', { ...gateReq(), fill, lots, violation });
      Object.keys(manual).forEach((k) => { manual[k] = false; });
      $('ob-manual').dataset.keys = '';
      ['ob-fill', 'ob-fill-lots', 'ob-signal', 'ob-entry'].forEach((id) => { $(id).value = ''; });
      const t = S.ctx.open;
      say('ob-msg', t ? `已記錄。現在去券商端掛停損 ${px(t.stop)}、停利 ${px(t.tp)}。` : '已記錄。');
      renderAll();
      showTab('pos');
    } catch (e) { say('ob-msg', e.message, true); }
  }
  $('ob-enter').addEventListener('click', () => enter(false));
  $('ob-viol').addEventListener('click', () => enter(true));

  // ---- 持倉 -----------------------------------------------------------------
  function renderPos() {
    const t = S.ctx.open;
    $('ob-nopos').hidden = !!t;
    $('ob-posbox').hidden = !t;
    document.querySelector('.ob-tabs [data-tab="pos"]').textContent = t ? '持倉 ●' : '持倉';
    if (!t) return;
    $('ob-poshead').textContent = `${t.mode === 'sim' ? '【模擬】' : ''}${t.side === 'long' ? '先買後賣' : '先賣後買'} ${t.lots} 張，${t.entry_time} 進場，最大虧損 ${fmt(t.risk)} 元` +
      (t.viol.length ? `（已記違規：${t.viol.join('、')}）` : '');
    $('ob-pstop').textContent = px(t.stop); $('ob-pen').textContent = px(t.entry); $('ob-ptp').textContent = px(t.tp);
    const b = toMin(S.cfg.flat) - nowMin();
    $('ob-posclock').textContent = b > 0
      ? `停損一到就出，不移、不攤平。距 ${S.cfg.flat} 出清還有 ${Math.floor(b)} 分。`
      : `已經過了 ${S.cfg.flat}，現在就出清。跌停出不掉就掛盤後定價 14:00–14:30。`;
    if (!$('ob-xtime').value && document.activeElement !== $('ob-xtime')) $('ob-xtime').value = hmNow();
  }
  $('ob-exit').addEventListener('click', async () => {
    try {
      const violations = [...document.querySelectorAll('.ob-xv:checked')].map((e) => e.value);
      S = await api('exit', { price: $('ob-xpx').value, time: $('ob-xtime').value, reason: $('ob-xwhy').value, note: $('ob-xnote').value, violations });
      const last = S.ctx.open ? null : '已記錄出場';
      ['ob-xpx', 'ob-xnote', 'ob-xtime'].forEach((id) => { $(id).value = ''; });
      document.querySelectorAll('.ob-xv').forEach((e) => { e.checked = false; });
      renderAll();
      say('ob-msg', last || '');
      showTab('log');
    } catch (e) { say('ob-xmsg', e.message, true); }
  });

  // ---- 盤前 -----------------------------------------------------------------
  $('ob-presave').addEventListener('click', async () => {
    try {
      S = await api('day', {
        equity: $('ob-eq').value, regime: $('ob-regime').value, events: $('ob-events').value,
        levels: $('ob-levels').value, c1: $('ob-c1').checked, c2: $('ob-c2').checked,
      });
      renderAll();
    } catch (e) { say('ob-premsg', e.message, true); }
  });

  // ---- 日誌 -----------------------------------------------------------------
  const WHY = { STOP: '停損', TARGET: '停利', EOD: '收盤前出清', MANUAL: '手動' };
  async function loadJournal() {
    let j;
    try { j = await api('journal?scope=' + (radio('ob-scope') || 'month')); } catch (e) { return; }
    const s = j.stats;
    $('ob-stats').innerHTML = [
      ['筆數', s.n], ['勝率', pct(s.win_rate)], ['淨損益', sg(s.net)], ['期望值', s.exp_r == null ? '—' : rf(s.exp_r) + ' R'],
      ['獲利因子', s.pf == null ? '—' : s.pf.toFixed(2)], ['規則遵守率', pct(s.compliance)],
      ['平均獲利', s.avg_win == null ? '—' : sg(s.avg_win)], ['平均虧損', s.avg_loss == null ? '—' : sg(s.avg_loss)],
      ['最大連虧', s.max_streak + ' 筆'], ['總成本', fmt(s.cost)], ['成本 ÷ 毛利', pct(s.cost_ratio)],
    ].map(([a, b]) => `<div><span>${a}</span><b>${esc(b)}</b></div>`).join('');
    const Q = [['ok_win', '照規則・賺'], ['ok_loss', '照規則・賠'], ['viol_win', '違規・賺'], ['viol_loss', '違規・賠']];
    $('ob-quad').innerHTML = Q.map(([k, n]) => { const [c, v] = j.quad[k]; return `<div class="${k === 'viol_win' && c ? 'danger' : ''}"><span>${n}</span><b>${c} 筆</b><small>${sg(v)} 元</small></div>`; }).join('');
    const mx = Math.max(1, ...j.days.map(([, v]) => Math.abs(v)));
    $('ob-days').innerHTML = j.days.length ? j.days.map(([d, v]) => {
      const w = ((Math.abs(v) / mx) * 100).toFixed(1);
      return `<div class="ob-day"><span>${esc(d.slice(5))}</span><div class="n">${v < 0 ? `<i style="width:${w}%"></i>` : ''}</div><div class="p">${v > 0 ? `<i style="width:${w}%"></i>` : ''}</div><span class="v">${sg(v)}</span></div>`;
    }).join('') : '<p class="ob-note">還沒有已平倉的實單。</p>';
    $('ob-rows').innerHTML = j.rows.length ? j.rows.map((t) => `<div class="ob-trade"><div class="t1"><span>${esc(t.date.slice(5))} ${esc(t.entry_time)}–${esc(t.exit_time)} ${t.side === 'long' ? '多' : '空'} ${esc(t.lots)} 張 ${px(t.entry)}→${px(t.exit)}</span><b class="${t.net > 0 ? 'up' : t.net < 0 ? 'down' : ''}">${sg(t.net)}</b></div>` +
      `<div class="t2"><span>${esc(WHY[t.reason] || t.reason)}・${rf(t.r)} R・${t.viol.length ? t.viol.map((v) => `<span class="ob-tag">${esc(v)}</span>`).join('') : '照規則'}</span><button class="link" type="button" data-del="${esc(t.id)}">刪除</button></div></div>`).join('')
      : '<p class="ob-note">這個範圍還沒有交易紀錄。</p>';
  }
  document.querySelectorAll('input[name="ob-scope"]').forEach((e) => e.addEventListener('change', loadJournal));
  $('ob-rows').addEventListener('click', async (e) => {
    const b = e.target.closest('button[data-del]');
    if (!b) return;
    if (!b.dataset.armed) {
      b.dataset.armed = '1'; b.textContent = '確定刪除？';
      setTimeout(() => { if (b.isConnected) { delete b.dataset.armed; b.textContent = '刪除'; } }, 4000);
      return;
    }
    try { S = await api('delete', { id: b.dataset.del }); renderAll(); loadJournal(); } catch (err) { say('ob-revmsg', err.message, true); }
  });
  $('ob-revsave').addEventListener('click', async () => {
    try { S = await api('day', { review: $('ob-review').value }); say('ob-revmsg', '已儲存'); } catch (e) { say('ob-revmsg', e.message, true); }
  });

  // ---- 設定 -----------------------------------------------------------------
  $('ob-cfgsave').addEventListener('click', async () => {
    const patch = { cap_lock: $('ob-caplock').checked };
    CFG.forEach(([k]) => { const v = $('ob-cfg-' + k).value; patch[k] = v === '' ? null : (k === 'no_new' || k === 'flat' ? v : Number(v)); });
    try {
      S = await api('config', patch);
      const reset = CFG.filter(([k]) => patch[k] != null && String(S.cfg[k]) !== String(patch[k])).map(([, l]) => l);
      fillCfg();
      renderAll();
      say('ob-cfgmsg', reset.length ? `已儲存，但這些欄位超出範圍、改回預設：${reset.join('、')}` : '已儲存', reset.length > 0);
    } catch (e) { say('ob-cfgmsg', e.message, true); }
  });

  // ---- 更新 -----------------------------------------------------------------
  function renderAll() {
    if (!S) return;
    renderState(); renderPre(); renderPos(); renderRules();
    replan();
  }
  async function refresh() {
    try {
      S = await api('state');
      if (!ready) { buildOnce(); ready = true; }
      renderAll();
    } catch (_) {
      $('ob-chip').textContent = '讀取失敗';
    }
  }
  refresh();
  setInterval(refresh, 15000);
})();
