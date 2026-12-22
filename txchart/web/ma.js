/* 均線（MA 5/10/20/60/120/240）與一般設定（顯示哪些週期、日週月 K 是否含夜盤）。
   均線在瀏覽器用目前週期的收盤價計算（簡單移動平均），每條可開關、改顏色與粗細。 */
(() => {
  const tx = window.txchart;
  const { chart, LWC } = tx;

  const TF_LABEL = {
    1: '1分', 5: '5分', 10: '10分', 15: '15分', 30: '30分', 60: '60分', 240: '240分', D: '日K', W: '週K', M: '月K',
  };
  let settings = null;
  let arr = []; // 目前週期的 K 棒，依時間排序
  const index = new Map(); // time → arr 索引
  const lines = new Map(); // period → LineSeries

  const maList = () => (settings && settings.ma) || [];
  const round = (v) => Number(v.toFixed(tx.digits + 1));

  // 以 i 為最後一根的 n 期平均；資料不足回傳 null
  function avgAt(i, n) {
    if (i < n - 1) return null;
    let sum = 0;
    for (let k = i - n + 1; k <= i; k++) sum += arr[k].close;
    return round(sum / n);
  }
  function sma(n) {
    const out = [];
    let sum = 0;
    for (let i = 0; i < arr.length; i++) {
      sum += arr[i].close;
      if (i >= n) sum -= arr[i - n].close;
      if (i >= n - 1) out.push({ time: arr[i].time, value: round(sum / n) });
    }
    return out;
  }

  function seriesFor(m) {
    let s = lines.get(m.period);
    if (!s) {
      s = chart.addSeries(LWC.LineSeries, {
        priceLineVisible: false, lastValueVisible: false, crosshairMarkerVisible: false,
        priceFormat: { type: 'price', precision: 1, minMove: 0.1 },
      });
      lines.set(m.period, s);
    }
    s.applyOptions({ color: m.color, lineWidth: m.width, visible: m.on });
    return s;
  }
  function redraw() {
    for (const m of maList()) seriesFor(m).setData(m.on ? sma(m.period) : []);
    tx.refreshLegend();
  }

  tx.onReload.push((tf, bars) => {
    arr = bars.slice();
    index.clear();
    arr.forEach((b, i) => index.set(b.time, i));
    redraw();
  });
  tx.onBars.push((tf, list) => {
    for (const b of list) {
      const last = arr[arr.length - 1];
      let i;
      if (last && b.time === last.time) { i = arr.length - 1; arr[i] = b; }
      else if (!last || b.time > last.time) { i = arr.push(b) - 1; index.set(b.time, i); }
      else continue; // 舊 K 被修正：主程式會整批重載
      for (const m of maList()) {
        if (!m.on) continue;
        const v = avgAt(i, m.period);
        if (v !== null) seriesFor(m).update({ time: b.time, value: v });
      }
    }
  });

  // 圖例：游標所在（或最新）那根 K 的均線值
  tx.legendExtras.push((time) => {
    const i = index.get(time);
    if (i === undefined) return '';
    return maList().filter((m) => m.on).map((m) => {
      const v = avgAt(i, m.period);
      return v === null ? '' : `<span class="ma-val" style="color:${m.color}">MA${m.period} <b style="color:${m.color}">${v.toFixed(tx.digits)}</b></span>`;
    }).join('');
  });

  // ---- 設定面板：週期、夜盤、均線 -----------------------------------------
  const box = document.getElementById('panel-general');

  async function save(patch) {
    const s = await tx.saveSettings(patch);
    if (!s) return;
    const nightChanged = settings && s.daily_night !== settings.daily_night;
    settings = s;
    tx.showTfs(s.tfs, s.tf);
    render();
    if (!nightChanged) redraw(); // 夜盤切換時伺服器會重算 K 棒並通知重載，那時再畫
  }

  function el(tag, props = {}, ...kids) {
    const e = Object.assign(document.createElement(tag), props);
    e.append(...kids);
    return e;
  }
  function check(checked, onChange) {
    const cb = el('input', { type: 'checkbox', checked });
    cb.addEventListener('change', () => onChange(cb.checked, cb));
    return cb;
  }

  function render() {
    if (!settings) return;
    box.innerHTML = '';

    // 配色
    const thSec = el('section', { className: 'mod' });
    thSec.append(el('div', { className: 'mod-head' }, el('strong', { textContent: '配色' })));
    const thChips = el('div', { className: 'tf-chips', role: 'radiogroup' });
    for (const [key, name] of [['dark', '深色（預設）'], ['klein', '克萊茵藍＋黃'], ['light', '淺色']]) {
      const rb = el('input', { type: 'radio', name: 'theme', value: key, checked: (settings.theme || 'dark') === key });
      rb.addEventListener('change', () => { tx.applyTheme(key); save({ theme: key }); });
      thChips.append(el('label', { className: 'layer' }, rb, name));
    }
    thSec.append(thChips);
    box.append(thSec);

    // 週期
    const tfSec = el('section', { className: 'mod' });
    tfSec.append(el('div', { className: 'mod-head' }, el('strong', { textContent: 'K 線週期' })));
    const chips = el('div', { className: 'tf-chips' });
    const shown = new Set(settings.tfs.map(String));
    for (const key of Object.keys(TF_LABEL)) { // 數字鍵會先依大小排，剛好是 1、5…240、D、W、M
      const cb = check(shown.has(key), (on, input) => {
        const next = Object.keys(TF_LABEL).filter((k) => (k === key ? on : shown.has(k)));
        if (!next.length) { input.checked = true; return; } // 至少留一個
        save({ tfs: next.map((k) => (/^\d+$/.test(k) ? Number(k) : k)) });
      });
      chips.append(el('label', { className: 'layer' }, cb, TF_LABEL[key]));
    }
    tfSec.append(chips);
    const night = check(settings.daily_night, (on) => save({ daily_night: on }));
    night.id = 'daily-night';
    tfSec.append(
      el('div', { className: 'field bool' }, night, el('label', { htmlFor: 'daily-night', textContent: '日／週／月 K 含夜盤' }),
        el('div', { className: 'help', textContent: '關閉＝只算日盤（與期交所、富果日 K 相同）；開啟＝前一晚夜盤併入隔天的日 K' })),
    );
    box.append(tfSec);

    // 均線
    const maSec = el('section', { className: 'mod' });
    maSec.append(el('div', { className: 'mod-head' }, el('strong', { textContent: '均線（MA）' }),
      el('span', { className: 'range', textContent: '顏色・粗細' })));
    for (const m of maList()) {
      const id = `ma-${m.period}`;
      const on = check(m.on, (v) => save({ ma: [{ period: m.period, on: v }] }));
      on.id = id;
      const color = el('input', { type: 'color', value: m.color, title: `MA${m.period} 顏色` });
      color.addEventListener('input', () => seriesFor({ ...m, color: color.value })); // 選色時先預覽，選定才存
      color.addEventListener('change', () => save({ ma: [{ period: m.period, color: color.value }] }));
      const width = el('select', { title: `MA${m.period} 粗細` });
      for (let w = 1; w <= 4; w++) width.append(el('option', { value: w, textContent: `${w}px`, selected: w === m.width }));
      width.addEventListener('change', () => save({ ma: [{ period: m.period, width: Number(width.value) }] }));
      const row = el('div', { className: 'ma-row' + (m.on ? '' : ' off') },
        on, el('label', { htmlFor: id, textContent: `MA${m.period}` }), color, width);
      row.style.setProperty('--ma', m.color);
      maSec.append(row);
    }
    box.append(maSec);
  }

  tx.ready.then((s) => {
    if (!s) return;
    settings = s;
    render();
    redraw();
  });
})();
