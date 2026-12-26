/* 交易明細匯出：把一場模擬的帳務整理成表格，再寫成 Excel（.xlsx）或 CSV。全部是純計算，不碰畫面，可在 node 測試。
   表格是 {name, columns: [{title, pnl}], rows}；格子是數字、文字、null（空白），或時間 {sec, day, text}。
   xlsx 其實是 zip 裡放幾個 XML，內容不多，自己寫就不必多帶一個程式庫（手機版也不能連網下載）。 */
const TXEXPORT = (() => {
  const CORE = typeof TXCORE !== 'undefined' ? TXCORE : require('./core.js');
  const XLSX = 'application/vnd.openxmlformats-officedocument.spreadsheetml.sheet';
  const STATUS = { working: '委託中', filled: '全部成交', cancelled: '已取消', expired: '已失效', rejected: '已退單' };
  const round = (v, digits = 2) => (v === null || v === undefined ? null : Math.round(v * 10 ** digits) / 10 ** digits || 0); // || 0：不要出現 −0
  const columns = (...titles) => titles.map((t) => ({ title: t.replace('*', ''), pnl: t[0] === '*' })); // * 開頭＝損益，賺紅賠綠

  // time：app.time，把秒數變成畫面上的文字；隱藏日期的模擬只給「第幾天」，匯出也不能洩漏日期
  function sheets(broker, meta, time) {
    const { s, cfg } = broker, name = (x) => CORE.PRODUCTS[x.product].name;
    const at = (sec, day = false) => (sec === null || sec === undefined ? null : meta.blind ? time(sec, day ? 'D' : null) : { sec, day, text: time(sec, day ? 'D' : null) });
    let sum = 0;
    const trades = {
      name: '交易明細',
      columns: columns('編號', '進場時間', '出場時間', '商品', '多空', '口數', '進場價', '出場價', '*點數', '*毛損益', '手續費＋期交稅', '*淨損益', '*累計淨損益', '持有分鐘', '最大浮盈點', '最大浮虧點', '出場原因'),
      rows: s.trades.map((t, i) => [i + 1, at(t.t0), at(t.t1), name(t), t.side > 0 ? '多' : '空', t.qty, round(t.entry), round(t.exit), round(t.points), t.gross, t.cost, t.net, sum += t.net,
        Math.floor(t.t1 / 60) - Math.floor(t.t0 / 60), round(t.mfe), round(t.mae), t.reason]),
    };
    const fills = {
      name: '成交紀錄',
      columns: columns('時間', '委託編號', '商品', '買賣', '口數', '成交價', '手續費', '期交稅', '*平倉淨損益', '原因'),
      rows: s.fills.map((f) => [at(f.time), f.id, name(f), f.side > 0 ? '買' : '賣', f.qty, round(f.price), f.fee, f.tax, f.net, f.reason]),
    };
    const orders = {
      name: '委託紀錄',
      columns: columns('編號', '委託時間', '商品', '買賣', '種類', '條件', '倉別', '口數', '委託價', '成交價', '停利點', '停損點', '移動停損點', '狀態', '結束時間', '說明'),
      rows: s.orders.map((o) => [o.id, at(o.time), name(o), o.side > 0 ? '買' : '賣', CORE.TYPES[o.type], o.type === 'limit' ? o.tif : null, o.closeOnly ? '只平倉' : '自動', o.qty,
        o.price === null ? '市價' : o.price, round(o.fill), o.tp, o.sl, o.trail, STATUS[o.status], at(o.done), o.reason]),
    };
    const positions = {
      name: '未平倉',
      columns: columns('進場時間', '商品', '多空', '口數', '均價', '現價', '*點數', '*未平倉損益', '停利價', '停損價', '移動停損點'),
      rows: Object.values(s.positions).map((p) => [at(p.time), name(p), p.side > 0 ? '多' : '空', p.qty, round(p.avg), broker.last, round((broker.last - p.avg) * p.side), Math.round(broker.unrealized(p.product)), p.tp, p.sl, p.trail]),
    };
    const equity = broker.account().equity;
    const days = {
      name: '每日帳務',
      columns: columns('交易日', '前日權益', '*平倉損益', '手續費', '期交稅', '平倉筆數', '*權益變動', '當日權益'),
      rows: [...s.days, { ...s.today, end: equity }].map((d) => [at(d.day * 86400, true), Math.round(d.start), d.gross, d.fee, d.tax, d.trades, Math.round(d.end - d.start), Math.round(d.end)]),
    };
    return { trades, fills, orders, positions, days, summary: summary(broker, meta, at) };
  }

  function summary(broker, meta, at) {
    const st = CORE.stats(broker), { cfg, s } = broker, groups = [st.all, st.long, st.short];
    const each = (title, fn) => [title, ...groups.map(fn)];
    return {
      name: '績效摘要',
      columns: columns('項目', '全部', '做多', '做空'),
      rows: [
        ['模擬名稱', meta.name || '未命名'], ['模擬開始', at(s.curve.length ? s.curve[0][0] : null)], ['目前走到', at(broker.time)], ['播放時段', cfg.dayOnly ? '只有日盤' : '日盤＋夜盤'],
        ['初始資金', cfg.capital], ['目前權益', Math.round(st.net + cfg.capital)], ['總損益（含未平倉）', Math.round(st.net)], ['報酬率 %', round(st.roi)],
        ['最大回撤', Math.round(st.maxdd)], ['最大回撤 %', round(st.maxddPct)], ['最長連虧筆數', st.maxStreak], ['手續費合計', st.fee], ['期交稅合計', st.tax], [],
        each('平倉淨損益', (g) => g.net), each('平倉筆數', (g) => g.count), each('獲利筆數', (g) => g.wins), each('勝率 %', (g) => round(g.winRate)), each('獲利因子', (g) => round(g.factor)),
        each('每筆期望值', (g) => round(g.expectancy, 0)), each('平均獲利', (g) => round(g.avgWin, 0)), each('平均虧損', (g) => round(g.avgLoss, 0)),
        each('最大單筆獲利', (g) => g.best), each('最大單筆虧損', (g) => g.worst), each('平均持有分鐘', (g) => (g.hold === null ? null : Math.round(g.hold / 60))), [],
        ...Object.entries(CORE.PRODUCTS).map(([k, p]) => [`${p.name}手續費（每口單邊）`, cfg.fees[k]]), ['期交稅（十萬分之）', cfg.tax], ['滑價（點）', cfg.slip],
      ],
    };
  }

  // ---- CSV ----
  function csv({ columns: cols, rows }) {
    const text = (c) => (c === null || c === undefined ? '' : typeof c === 'object' ? c.text : String(c));
    const lines = [cols.map((c) => c.title), ...rows].map((r) => r.map((c) => `"${text(c).replace(/"/g, '""')}"`).join(','));
    return '\ufeff' + lines.join('\r\n'); // BOM：Excel 才會用 UTF-8 開
  }

  // ---- Excel ----
  // 儲存格樣式的編號，順序對應 STYLES 裡的 cellXfs
  const STYLE = { head: 1, time: 2, day: 3, int: 4, real: 5, pnlInt: 6, pnlReal: 7 };
  const FORMATS = ['yyyy/mm/dd hh:mm', 'yyyy/mm/dd', '#,##0', '#,##0.00', '[Red]+#,##0;[Color10]-#,##0;0', '[Red]+#,##0.00;[Color10]-#,##0.00;0'];
  const NS = 'http://schemas.openxmlformats.org/spreadsheetml/2006/main', REL = 'http://schemas.openxmlformats.org/officeDocument/2006/relationships';
  const XML = '<?xml version="1.0" encoding="UTF-8" standalone="yes"?>\n';
  // XML 不允許的控制字元直接拿掉，不然 Excel 會說檔案毀損
  const esc = (v) => String(v).replace(/[^\t\n\r\u0020-\ud7ff\ue000-\ufffd\u{10000}-\u{10ffff}]/gu, '').replace(/[&<>"]/g, (c) => ({ '&': '&amp;', '<': '&lt;', '>': '&gt;', '"': '&quot;' }[c]));
  const letter = (i) => (i < 26 ? '' : String.fromCharCode(64 + Math.floor(i / 26))) + String.fromCharCode(65 + (i % 26));
  const STYLES = `${XML}<styleSheet xmlns="${NS}"><numFmts count="${FORMATS.length}">${FORMATS.map((f, i) => `<numFmt numFmtId="${164 + i}" formatCode="${esc(f)}"/>`).join('')}</numFmts>`
    + '<fonts count="2"><font><sz val="11"/><name val="Microsoft JhengHei"/></font><font><b/><sz val="11"/><name val="Microsoft JhengHei"/></font></fonts>'
    + '<fills count="3"><fill><patternFill patternType="none"/></fill><fill><patternFill patternType="gray125"/></fill><fill><patternFill patternType="solid"><fgColor rgb="FFE7ECF3"/><bgColor indexed="64"/></patternFill></fill></fills>'
    + '<borders count="1"><border><left/><right/><top/><bottom/><diagonal/></border></borders><cellStyleXfs count="1"><xf numFmtId="0" fontId="0" fillId="0" borderId="0"/></cellStyleXfs>'
    + `<cellXfs count="${FORMATS.length + 2}"><xf numFmtId="0" fontId="0" fillId="0" borderId="0" xfId="0"/><xf numFmtId="0" fontId="1" fillId="2" borderId="0" xfId="0" applyFont="1" applyFill="1"/>`
    + `${FORMATS.map((f, i) => `<xf numFmtId="${164 + i}" fontId="0" fillId="0" borderId="0" xfId="0" applyNumberFormat="1"/>`).join('')}</cellXfs>`
    + '<cellStyles count="1"><cellStyle name="Normal" xfId="0" builtinId="0"/></cellStyles></styleSheet>';

  function cell(ref, v, pnl, style) {
    if (v === null || v === undefined || v === '') return '';
    if (typeof v === 'object') return `<c r="${ref}" s="${v.day ? STYLE.day : STYLE.time}"><v>${Math.round((v.sec / 86400 + 25569) * 1e10) / 1e10}</v></c>`; // Excel 的日期是從 1899-12-30 起的天數
    if (typeof v === 'number') {
      const whole = Number.isInteger(v);
      return `<c r="${ref}" s="${pnl ? (whole ? STYLE.pnlInt : STYLE.pnlReal) : whole ? STYLE.int : STYLE.real}"><v>${v}</v></c>`;
    }
    return `<c r="${ref}"${style ? ` s="${style}"` : ''} t="inlineStr"><is><t xml:space="preserve">${esc(v)}</t></is></c>`;
  }
  function worksheet({ columns: cols, rows }) {
    const size = (v) => (v === null || v === undefined ? 0 : typeof v === 'object' ? (v.day ? 10 : 16) : typeof v === 'number' ? v.toLocaleString('en-US').length + 1 : [...v].reduce((n, c) => n + (c > '\u00ff' ? 2 : 1), 0));
    const widths = cols.map((c, i) => Math.min(44, rows.reduce((w, r) => Math.max(w, size(r[i])), size(c.title) + 3) + 2)); // 標題多留篩選箭頭的位置
    const line = (values, n, style) => `<row r="${n}">${values.map((v, i) => cell(`${letter(i)}${n}`, v, cols[i].pnl, style)).join('')}</row>`;
    return `${XML}<worksheet xmlns="${NS}"><sheetViews><sheetView workbookViewId="0"><pane ySplit="1" topLeftCell="A2" activePane="bottomLeft" state="frozen"/></sheetView></sheetViews>`
      + `<cols>${widths.map((w, i) => `<col min="${i + 1}" max="${i + 1}" width="${w}" customWidth="1"/>`).join('')}</cols>`
      + `<sheetData>${line(cols.map((c) => c.title), 1, STYLE.head)}${rows.map((r, i) => line(r, i + 2)).join('')}</sheetData>`
      + `${rows.length ? `<autoFilter ref="A1:${letter(cols.length - 1)}${rows.length + 1}"/>` : ''}</worksheet>`;
  }
  function xlsx(list, now = new Date()) {
    const each = (fn) => list.map((s, i) => fn(s, i + 1)).join('');
    const TYPE = 'application/vnd.openxmlformats-officedocument.spreadsheetml', PKG = 'http://schemas.openxmlformats.org/package/2006';
    return zip([
      ['[Content_Types].xml', `${XML}<Types xmlns="${PKG}/content-types"><Default Extension="rels" ContentType="application/vnd.openxmlformats-package.relationships+xml"/><Default Extension="xml" ContentType="application/xml"/><Override PartName="/xl/workbook.xml" ContentType="${TYPE}.sheet.main+xml"/><Override PartName="/xl/styles.xml" ContentType="${TYPE}.styles+xml"/>${each((s, n) => `<Override PartName="/xl/worksheets/sheet${n}.xml" ContentType="${TYPE}.worksheet+xml"/>`)}</Types>`],
      ['_rels/.rels', `${XML}<Relationships xmlns="${PKG}/relationships"><Relationship Id="rId1" Type="${REL}/officeDocument" Target="xl/workbook.xml"/></Relationships>`],
      ['xl/workbook.xml', `${XML}<workbook xmlns="${NS}" xmlns:r="${REL}"><sheets>${each((s, n) => `<sheet name="${esc(s.name)}" sheetId="${n}" r:id="rId${n}"/>`)}</sheets></workbook>`],
      ['xl/_rels/workbook.xml.rels', `${XML}<Relationships xmlns="${PKG}/relationships">${each((s, n) => `<Relationship Id="rId${n}" Type="${REL}/worksheet" Target="worksheets/sheet${n}.xml"/>`)}<Relationship Id="rId${list.length + 1}" Type="${REL}/styles" Target="styles.xml"/></Relationships>`],
      ['xl/styles.xml', STYLES],
      ...list.map((s, i) => [`xl/worksheets/sheet${i + 1}.xml`, worksheet(s)]),
    ], now);
  }

  // ---- zip（不壓縮） ----
  const CRC = Uint32Array.from({ length: 256 }, (_, n) => { for (let k = 0; k < 8; k++) n = n & 1 ? (n >>> 1) ^ 0xedb88320 : n >>> 1; return n >>> 0; });
  function crc32(bytes) { let c = 0xffffffff; for (const b of bytes) c = (c >>> 8) ^ CRC[(c ^ b) & 255]; return (c ^ 0xffffffff) >>> 0; }
  function zip(files, now) {
    const utf8 = new TextEncoder(), parts = [], index = [];
    const time = (now.getHours() << 11) | (now.getMinutes() << 5) | (now.getSeconds() >> 1), date = ((now.getFullYear() - 1980) << 9) | ((now.getMonth() + 1) << 5) | now.getDate();
    const record = (fields) => { // [位元組數, 值]，小端序
      const view = new DataView(new ArrayBuffer(fields.reduce((n, [size]) => n + size, 0)));
      let p = 0;
      for (const [size, v] of fields) { if (size === 2) view.setUint16(p, v, true); else view.setUint32(p, v, true); p += size; }
      return new Uint8Array(view.buffer);
    };
    let offset = 0;
    for (const [path, text] of files) {
      const name = utf8.encode(path), body = utf8.encode(text);
      const common = [[2, 20], [2, 0x0800], [2, 0], [2, time], [2, date], [4, crc32(body)], [4, body.length], [4, body.length], [2, name.length], [2, 0]];
      parts.push(record([[4, 0x04034b50], ...common]), name, body);
      index.push(record([[4, 0x02014b50], [2, 20], ...common, [2, 0], [2, 0], [2, 0], [4, 0], [4, offset]]), name);
      offset += 30 + name.length + body.length;
    }
    const size = index.reduce((n, p) => n + p.length, 0);
    const all = [...parts, ...index, record([[4, 0x06054b50], [2, 0], [2, 0], [2, files.length], [2, files.length], [4, size], [4, offset], [2, 0]])];
    const out = new Uint8Array(all.reduce((n, p) => n + p.length, 0));
    let p = 0;
    for (const part of all) { out.set(part, p); p += part.length; }
    return out;
  }

  // 檔名：模擬名稱裡不能放進檔名的字元換成底線
  function fileName(meta, now = new Date()) {
    const p = (n) => String(n).padStart(2, '0'), stamp = `${now.getFullYear()}${p(now.getMonth() + 1)}${p(now.getDate())}-${p(now.getHours())}${p(now.getMinutes())}${p(now.getSeconds())}`;
    const name = (meta.name || '').replace(/[\\/:*?"<>|%\u0000-\u001f]/g, '_').trim();
    return `TXReplay交易明細_${name ? `${name}_` : ''}${stamp}.xlsx`;
  }

  return { XLSX, STATUS, sheets, csv, xlsx, fileName };
})();

if (typeof module !== 'undefined' && module.exports) module.exports = TXEXPORT;
