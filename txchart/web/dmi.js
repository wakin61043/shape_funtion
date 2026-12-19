/* DMI＋ADX 副圖（Wilder）：+DI、−DI、ADX 三條線與 ADX 強弱參考線；週期、平滑、顏色可在「設定」調整。
   算法與 TradingView 內建 DMI（ta.dmi）相同：TR、+DM、−DM 用 RMA 平滑（前 n 根簡單平均起算），
   DX = 100 × |+DI − −DI| ÷ (+DI + −DI)，ADX 再用 RMA 平滑 DX。
   計算放在 TXDMI（純函式，可在 node 測試），畫圖部分只在瀏覽器執行。 */
const TXDMI = (() => {
  // 第 i 根（i ≥ 1）的真實區間與方向移動
  function raw(h, l, c, i) {
    const tr = Math.max(h[i] - l[i], Math.abs(h[i] - c[i - 1]), Math.abs(l[i] - c[i - 1]));
    const up = h[i] - h[i - 1], down = l[i - 1] - l[i];
    return { tr, pdm: up > down && up > 0 ? up : 0, mdm: down > up && down > 0 ? down : 0 };
  }

  // 由平滑後的 TR／DM 算 DI 與 DX；TR 為 0（完全沒波動）時沿用前一根的 DI
  function di(s, i) {
    if (s.atr[i] > 0) {
      s.plus[i] = (100 * s.apdm[i]) / s.atr[i];
      s.minus[i] = (100 * s.amdm[i]) / s.atr[i];
    } else {
      s.plus[i] = i > 0 && s.plus[i - 1] != null ? s.plus[i - 1] : 0;
      s.minus[i] = i > 0 && s.minus[i - 1] != null ? s.minus[i - 1] : 0;
    }
    const sum = s.plus[i] + s.minus[i];
    s.dx[i] = sum === 0 ? 0 : (100 * Math.abs(s.plus[i] - s.minus[i])) / sum;
  }

  const blank = (len) => {
    const a = () => new Array(len).fill(null);
    return { atr: a(), apdm: a(), amdm: a(), plus: a(), minus: a(), dx: a(), adx: a() };
  };

  // 回傳 {plus, minus, adx, ...}：DI 從第 n 根起有值，ADX 從第 n + m − 1 根起有值，之前為 null
  function compute(h, l, c, n, m) {
    const len = c.length;
    const s = blank(len);
    if (len <= n) return s;
    let tr = 0, pdm = 0, mdm = 0;
    for (let i = 1; i <= n; i++) {
      const r = raw(h, l, c, i);
      tr += r.tr; pdm += r.pdm; mdm += r.mdm;
    }
    s.atr[n] = tr / n; s.apdm[n] = pdm / n; s.amdm[n] = mdm / n;
    di(s, n);
    for (let i = n + 1; i < len; i++) smooth(h, l, c, i, n, s);
    const first = n + m - 1;
    if (len > first) {
      let sum = 0;
      for (let i = n; i <= first; i++) sum += s.dx[i];
      s.adx[first] = sum / m;
      for (let i = first + 1; i < len; i++) s.adx[i] = (s.adx[i - 1] * (m - 1) + s.dx[i]) / m;
    }
    return s;
  }

  function smooth(h, l, c, i, n, s) {
    const r = raw(h, l, c, i);
    s.atr[i] = (s.atr[i - 1] * (n - 1) + r.tr) / n;
    s.apdm[i] = (s.apdm[i - 1] * (n - 1) + r.pdm) / n;
    s.amdm[i] = (s.amdm[i - 1] * (n - 1) + r.mdm) / n;
    di(s, i);
  }

  // 只更新第 i 根（需要 i − 1 的平滑值與 ADX 已經有值，也就是 i ≥ n + m）
  function step(h, l, c, i, n, m, s) {
    smooth(h, l, c, i, n, s);
    s.adx[i] = (s.adx[i - 1] * (m - 1) + s.dx[i]) / m;
  }

  return { compute, step, blank };
})();

if (typeof module !== 'undefined' && module.exports) {
  module.exports = TXDMI;
} else {
  (() => {
    const tx = window.txchart;
    const { chart, LWC } = tx;
    const KEYS = ['plus', 'minus', 'adx'];
    const LABEL = { plus: '+DI', minus: '−DI', adx: 'ADX' };
    // 從 0 起算，並把參考線包含進來，免得 ADX 很低時看不到參考線
    const RANGE = (base) => {
      const r = base();
      const top = r && r.priceRange ? r.priceRange.maxValue : 0;
      return { ...(r || {}), priceRange: { minValue: 0, maxValue: Math.max(top, cfg.level + 5) } };
    };

    let cfg = null;
    let arr = [], H = [], L = [], C = [];
    const index = new Map();
    let st = TXDMI.blank(0);
    let lines = null, guide = null;

    function ensure() {
      if (lines) return;
      const paneIdx = chart.panes().length; // 新開一個窗格放在最下方
      lines = {};
      for (const k of KEYS) {
        lines[k] = chart.addSeries(LWC.LineSeries, {
          priceLineVisible: false, lastValueVisible: true, crosshairMarkerVisible: true,
          priceFormat: { type: 'price', precision: 1, minMove: 0.1 }, autoscaleInfoProvider: RANGE,
        }, paneIdx);
      }
      lines.adx.getPane().setStretchFactor(0.4);
    }
    function teardown() {
      if (!lines) return;
      KEYS.forEach((k) => chart.removeSeries(lines[k])); // 窗格沒有序列後圖表會自動移除
      lines = null; guide = null;
    }

    function style() {
      for (const k of KEYS) lines[k].applyOptions({ color: cfg[`${k}_color`], lineWidth: cfg.width });
      if (guide) lines.adx.removePriceLine(guide);
      guide = lines.adx.createPriceLine({
        price: cfg.level, color: tx.color('--muted'), lineWidth: 1, lineStyle: LWC.LineStyle.Dashed,
        axisLabelVisible: true, title: '',
      });
    }

    function setAll() {
      for (const k of KEYS) {
        const vals = st[k], out = [];
        for (let i = 0; i < arr.length; i++) if (vals[i] != null) out.push({ time: arr[i].time, value: vals[i] });
        lines[k].setData(out);
      }
    }

    function redraw() {
      if (!cfg) return;
      if (!cfg.on) { teardown(); tx.refreshLegend(); return; }
      ensure();
      style();
      st = TXDMI.compute(H, L, C, cfg.period, cfg.smooth);
      setAll();
      tx.refreshLegend();
    }

    tx.onReload.push((tf, bars) => {
      arr = bars.slice();
      H = arr.map((b) => b.high); L = arr.map((b) => b.low); C = arr.map((b) => b.close);
      index.clear();
      arr.forEach((b, i) => index.set(b.time, i));
      redraw();
    });
    tx.onBars.push((tf, list) => {
      if (!cfg || !cfg.on || !lines) return;
      for (const b of list) {
        const last = arr[arr.length - 1];
        let i;
        if (last && b.time === last.time) i = arr.length - 1;
        else if (!last || b.time > last.time) {
          i = arr.push(b) - 1; index.set(b.time, i);
          for (const k of Object.keys(st)) st[k].push(null);
        } else continue; // 舊 K 被修正：主程式會整批重載
        arr[i] = b; H[i] = b.high; L[i] = b.low; C[i] = b.close;
        if (i < cfg.period + cfg.smooth) { st = TXDMI.compute(H, L, C, cfg.period, cfg.smooth); setAll(); continue; }
        TXDMI.step(H, L, C, i, cfg.period, cfg.smooth, st);
        for (const k of KEYS) lines[k].update({ time: b.time, value: st[k][i] });
      }
    });
    tx.onTheme.push(() => { if (lines) style(); });

    tx.legendExtras.push((time) => {
      if (!cfg || !cfg.on) return '';
      const i = index.get(time);
      if (i === undefined || st.plus[i] == null) return '';
      return `<span class="ma-val">DMI${cfg.period}` + KEYS.map((k) => (st[k][i] == null ? ''
        : ` <span style="color:${cfg[`${k}_color`]}">${LABEL[k]} <b>${st[k][i].toFixed(1)}</b></span>`)).join('') + '</span>';
    });

    // ---- 設定面板 -------------------------------------------------------------
    const box = document.getElementById('panel-dmi');
    const el = (tag, props = {}, ...kids) => { const e = Object.assign(document.createElement(tag), props); e.append(...kids); return e; };

    async function save(patch) {
      const s = await tx.saveSettings({ dmi: patch });
      if (!s || !s.dmi) return;
      cfg = s.dmi;
      render();
      redraw();
    }
    function numField(key, label, lo, hi, help) {
      const id = `dmi-${key}`;
      const input = el('input', { type: 'number', id, min: lo, max: hi, step: 1, value: cfg[key] });
      input.addEventListener('change', () => { if (input.checkValidity() && input.value !== '') save({ [key]: Number(input.value) }); });
      return el('div', { className: 'field' }, el('label', { htmlFor: id, textContent: label }), input,
        el('span', { className: 'range', textContent: `${lo}～${hi}` }), help ? el('div', { className: 'help', textContent: help }) : '');
    }
    function colorRow(k) {
      const color = el('input', { type: 'color', value: cfg[`${k}_color`], title: `${LABEL[k]} 顏色` });
      color.addEventListener('input', () => { if (lines) lines[k].applyOptions({ color: color.value }); }); // 選色時先預覽，選定才存
      color.addEventListener('change', () => save({ [`${k}_color`]: color.value }));
      return el('label', { className: 'dmi-color' }, color, LABEL[k]);
    }
    function render() {
      if (!cfg) return;
      box.innerHTML = '';
      const on = el('input', { type: 'checkbox', checked: cfg.on, id: 'dmi-on' });
      on.addEventListener('change', () => save({ on: on.checked }));
      const width = el('select', { title: 'DMI 線條粗細' });
      for (let w = 1; w <= 4; w++) width.append(el('option', { value: w, textContent: `${w}px`, selected: w === cfg.width }));
      width.addEventListener('change', () => save({ width: Number(width.value) }));

      const sec = el('section', { className: 'mod' + (cfg.on ? '' : ' off') });
      sec.append(
        el('div', { className: 'mod-head' }, el('label', { htmlFor: 'dmi-on' }, on, 'DMI＋ADX 副圖'), el('span', { className: 'rsi-style' }, width)),
        el('div', { className: 'dmi-colors' }, ...KEYS.map(colorRow)),
        numField('period', 'DI 週期', 2, 50, 'Wilder 平滑；預設 14，與 TradingView 內建 DMI 相同'),
        numField('smooth', 'ADX 平滑', 2, 50),
        numField('level', 'ADX 參考線', 10, 50, '+DI 在 −DI 之上偏多、之下偏空；ADX 在參考線之上且上升代表趨勢明確，之下多半是盤整'),
      );
      box.append(sec);
    }

    tx.ready.then((s) => {
      if (!s || !s.dmi) return;
      cfg = s.dmi;
      render();
      redraw();
    });
  })();
}
