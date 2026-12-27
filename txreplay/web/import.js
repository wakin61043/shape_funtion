/* 匯入歷史交易明細：把 Excel（.xlsx）或 CSV 讀成一筆一筆的進出場。全部是純計算，不碰畫面，可在 node 測試。
   認得兩種表格，看標題列判斷，不看工作表名稱：
   - 一列一筆交易：進場時間、出場時間、商品、多空、口數、進場價、出場價（「匯出明細」的交易明細）
   - 一列一筆成交：時間、商品、買賣、口數、成交價（「匯出明細」的成交紀錄，或自己整理的 time,product,side,price,lots）
     這種會用平均成本法配對成一筆一筆交易，跟模擬的帳務算法相同。
   時間一律是「台北時間從 1970-01-01 起的秒數」。 */
const TXIMPORT = (() => {
  const CORE = typeof TXCORE !== 'undefined' ? TXCORE : require('./core.js');
  class ImportError extends Error {}
  const MAX_BYTES = 20 * 1024 * 1024;

  // ---- 欄位 ----
  const NAMES = {
    t0: ['進場時間', '進場'], t1: ['出場時間', '出場'], entry: ['進場價', '進場價格'], exit: ['出場價', '出場價格'], long: ['多空', '方向'], net: ['淨損益'], points: ['點數'], avg: ['均價'],
    time: ['時間', '成交時間', '日期時間', 'time', 'datetime'], date: ['日期', '成交日期', '交易日期', 'date'], side: ['買賣', '買賣別', 'side', 'b/s'], price: ['成交價', '成交價格', '成交均價', '價格', 'price'],
    product: ['商品', '商品名稱', '商品代號', '契約', 'product', 'symbol'], qty: ['口數', '成交口數', '數量', '成交數量', 'lots', 'qty', 'quantity'],
    fee: ['手續費', 'fee'], tax: ['期交稅', '交易稅', '稅', 'tax'], reason: ['出場原因', '原因', 'reason'],
  };
  const KINDS = {
    trades: ['t0', 't1', 'product', 'long', 'qty', 'entry', 'exit'],
    opens: ['t0', 'product', 'long', 'qty', 'avg'],
    fills: ['time', 'product', 'side', 'qty', 'price'],
  };
  const text = (v) => (v === null || v === undefined ? '' : String(v).trim());
  function headerOf(row) { // 標題列 → {欄位: 第幾欄}
    const cells = row.map((c) => text(c).toLowerCase()), at = {};
    for (const [key, names] of Object.entries(NAMES)) { const i = cells.findIndex((c) => names.includes(c)); if (i >= 0) at[key] = i; }
    return at;
  }
  function find(rows) { // 標題不一定在第一列：券商的檔案前面常有帳號、查詢日期
    for (let r = 0; r < Math.min(rows.length, 30); r++) {
      const at = headerOf(rows[r]);
      for (const [kind, need] of Object.entries(KINDS)) if (need.every((k) => k in at)) return { kind, rows: rows.slice(r + 1).map((row) => (key) => (key in at ? row[at[key]] : null)) };
    }
    return null;
  }

  // ---- 格子的內容 ----
  const HIDDEN = /^[第前]\s*\d+\s*天/;
  function seconds(value, date = null) {
    if (typeof value === 'number' && value < 1 && date !== null) { const d = seconds(typeof date === 'number' ? date : `${text(date)} 00:00`); return d === null ? null : d + Math.round(value * 86400); } // Excel：日期與時間分兩欄
    if (typeof value === 'number') return value > 20000 && value < 80000 ? Math.round((value - 25569) * 86400) : null; // Excel 的日期：從 1899-12-30 起的天數
    const s = text(value).replace(/(:\d{2})\.\d+/, '$1'); // 不要毫秒
    if (HIDDEN.test(s)) throw new ImportError('這份明細是「隱藏日期」的模擬匯出的，裡面只有第幾天、沒有真正的日期，沒辦法對到 K 線上');
    const clock = s.match(/(上午|下午|AM|PM)?\s*(\d{1,2}):(\d{2})(?::(\d{2}))?\s*(AM|PM)?/i), day = s.match(/(\d{4})[-/.年]?(\d{1,2})[-/.月]?(\d{1,2})/);
    if (!clock) return null;
    if (!day) { const d = date === null ? null : seconds(typeof date === 'number' ? Math.floor(date) : `${text(date)} 00:00`); return d === null ? null : seconds(`1970-01-01 ${s}`) + d; }
    let h = Number(clock[2]);
    const half = (clock[1] || clock[5] || '').toUpperCase();
    if (half) h = (h % 12) + (half === '下午' || half === 'PM' ? 12 : 0);
    const ms = Date.UTC(Number(day[1]), Number(day[2]) - 1, Number(day[3]), h, Number(clock[3]), Number(clock[4] || 0));
    return Number.isFinite(ms) && Number(day[2]) <= 12 && h < 24 ? ms / 1000 : null;
  }
  const number = (v) => { if (typeof v === 'number') return v; const s = text(v).replace(/[,\s$＋+]/g, ''); return s !== '' && Number.isFinite(Number(s)) ? Number(s) : null; };
  function product(v) {
    const s = text(v).toUpperCase();
    if (/小型|小台|小臺|^MTX|^MXF/.test(s)) return 'MTX';
    if (/微型|微台|微臺|^TMF/.test(s)) return 'TMF';
    if (/大台|大臺|臺股期|台股期|臺指期|台指期|^TXF?(\d|[A-L]\d|$)|^FITX/.test(s)) return 'TX';
    return null;
  }
  function side(v) {
    const s = text(v).toUpperCase();
    if (/^(多|買|B$|BUY|LONG|\+?1$)/.test(s)) return 1;
    if (/^(空|賣|S$|SELL|SHORT|-1$)/.test(s)) return -1;
    return null;
  }

  // ---- 整理成交易 ----
  // tables：每個工作表的 rows。回傳 {trades, opens, skipped, gross}；adds＝分批進場時每一次的進場
  function build(tables) {
    const found = {};
    for (const rows of tables) { const t = find(rows); if (t && !found[t.kind]) found[t.kind] = t.rows; }
    if (!found.trades && !found.fills) {
      throw new ImportError('找不到交易明細。需要這些欄位：進場時間、出場時間、商品、多空、口數、進場價、出場價；或是：時間、商品、買賣、口數、成交價');
    }
    let skipped = 0;
    const collect = (rows, fn) => (rows || []).map((get) => {
      if (['t0', 'time', 'entry', 'price', 'avg'].every((k) => text(get(k)) === '')) return null; // 空白列、合計列
      const x = fn(get);
      if (Object.entries(x).some(([k, v]) => v === null && !['net', 'cost'].includes(k)) || !(x.qty > 0)) { skipped++; return null; }
      return x;
    }).filter(Boolean);
    const useTrades = !!found.trades;
    const fills = collect(useTrades ? null : found.fills, readFill).sort((a, b) => a.t - b.t);
    let trades, opens, gross = false;
    if (useTrades) {
      trades = collect(found.trades, (g) => ({ product: product(g('product')), side: side(g('long')), qty: number(g('qty')), t0: seconds(g('t0')), t1: seconds(g('t1')), entry: number(g('entry')), exit: number(g('exit')), net: number(g('net')), reason: text(g('reason')) }));
      opens = collect(found.opens, (g) => ({ product: product(g('product')), side: side(g('long')), qty: number(g('qty')), t0: seconds(g('t0')), entry: number(g('avg')) }));
      const all = []; // 有成交紀錄時，用來找出分批進場的每一個點；讀不懂的列略過就好
      for (const g of found.fills || []) { const f = readFill(g); if (f.t !== null && f.side && f.product && f.price !== null) all.push(f); }
      for (const x of [...trades, ...opens]) {
        const adds = all.filter((f) => f.product === x.product && f.side === x.side && f.t >= x.t0 && (f.t === x.t0 || x.t1 === undefined || f.t < x.t1));
        x.adds = adds.length > 1 ? adds.map((f) => ({ t: f.t, price: f.price, qty: f.qty })) : [];
      }
      for (const t of trades) if (t.net === null) { t.net = profit(t); gross = true; }
    } else {
      ({ trades, opens } = pair(fills));
      gross = fills.some((f) => f.cost === null);
    }
    trades.sort((a, b) => a.t0 - b.t0 || a.t1 - b.t1);
    for (const t of trades) t.points = Math.round((t.exit - t.entry) * t.side * 100) / 100 || 0;
    if (!trades.length && !opens.length) throw new ImportError(skipped ? `明細裡的 ${skipped} 列都讀不懂。商品只支援大台、小台、微台，時間要有日期` : '這份明細裡沒有任何交易');
    return { trades, opens, skipped, gross };
  }
  function readFill(g) {
    const fee = number(g('fee')), tax = number(g('tax'));
    return { product: product(g('product')), side: side(g('side')), qty: number(g('qty')), t: seconds(g('time'), g('date')), price: number(g('price')), cost: fee === null && tax === null ? null : (fee || 0) + (tax || 0), reason: text(g('reason')) };
  }
  const profit = (t) => Math.round((t.exit - t.entry) * t.side * t.qty * CORE.PRODUCTS[t.product].point);
  function pair(fills) { // 平均成本法：同方向加碼攤平均價，反方向先平倉、多的再反手
    const held = {}, trades = [];
    for (const f of fills) {
      let p = held[f.product], left = f.qty;
      const each = (f.cost || 0) / f.qty;
      if (p && p.side !== f.side) {
        const qty = Math.min(left, p.qty), t = { product: f.product, side: p.side, qty, t0: p.t0, t1: f.t, entry: Math.round(p.avg * 100) / 100, exit: f.price, reason: f.reason, adds: p.adds.length > 1 ? [...p.adds] : [] };
        const cost = (p.cost * qty) / p.qty;
        t.net = Math.round((f.price - p.avg) * p.side * qty * CORE.PRODUCTS[f.product].point - cost - each * qty);
        trades.push(t);
        p.qty -= qty; p.cost -= cost; left -= qty;
        if (!p.qty) { delete held[f.product]; p = null; }
      }
      if (!left) continue;
      if (!p) p = held[f.product] = { side: f.side, qty: 0, avg: 0, cost: 0, t0: f.t, adds: [] };
      p.avg = (p.avg * p.qty + f.price * left) / (p.qty + left);
      p.qty += left; p.cost += each * left; p.adds.push({ t: f.t, price: f.price, qty: left });
    }
    const opens = Object.entries(held).map(([name, p]) => ({ product: name, side: p.side, qty: p.qty, t0: p.t0, entry: Math.round(p.avg * 100) / 100, adds: p.adds.length > 1 ? p.adds : [] }));
    return { trades, opens };
  }

  // ---- 對到行情 ----
  // 這個時間在哪一根 1 分 K（剛好沒有成交的分鐘就用前一根）；不在行情範圍內回傳 -1
  function barAt(mkt, sec) {
    const minute = Math.floor(sec / 60), i = mkt.find(minute);
    if (i < mkt.n && mkt.t[i] === minute) return i;
    return i > 0 && i < mkt.n ? i - 1 : i === mkt.n && mkt.n && minute - mkt.t[mkt.n - 1] < 60 ? i - 1 : -1;
  }
  // 拿掉行情範圍外的；off＝價格離當時行情太遠的筆數（時間、商品或合約月份可能不同）
  function match(data, mkt) {
    const inside = (x) => barAt(mkt, x.t0) >= 0 && (x.t1 === undefined || barAt(mkt, x.t1) >= 0);
    const trades = data.trades.filter(inside), opens = data.opens.filter(inside);
    const far = (sec, price) => {
      const i = barAt(mkt, sec);
      let lo = Infinity, hi = -Infinity;
      for (let j = Math.max(0, i - 5); j <= Math.min(mkt.n - 1, i + 5); j++) { lo = Math.min(lo, mkt.l[j]); hi = Math.max(hi, mkt.h[j]); }
      return price < lo - 30 || price > hi + 30;
    };
    const off = [...trades, ...opens].filter((x) => (x.adds.length ? x.adds.some((a) => far(a.t, a.price)) : far(x.t0, x.entry)) || (x.t1 !== undefined && far(x.t1, x.exit))).length;
    return { ...data, trades, opens, outside: data.trades.length + data.opens.length - trades.length - opens.length, off };
  }

  // ---- CSV ----
  function decode(bytes) { // Excel 在繁體中文 Windows 另存的 CSV 是 Big5
    if (bytes[0] === 0xff && bytes[1] === 0xfe) return new TextDecoder('utf-16le').decode(bytes);
    try { return new TextDecoder('utf-8', { fatal: true }).decode(bytes); } catch (_) { return new TextDecoder('big5').decode(bytes); }
  }
  function csvRows(content) {
    const head = content.slice(0, 2000), sep = [',', '\t', ';'].sort((a, b) => head.split(b).length - head.split(a).length)[0];
    const rows = [];
    let row = [], cell = '', quoted = false;
    for (let i = 0; i < content.length; i++) {
      const c = content[i];
      if (quoted) { if (c !== '"') cell += c; else if (content[i + 1] === '"') { cell += '"'; i++; } else quoted = false; continue; }
      if (c === '"' && cell === '') quoted = true;
      else if (c === sep) { row.push(cell); cell = ''; }
      else if (c === '\n') { row.push(cell); rows.push(row); row = []; cell = ''; }
      else if (c !== '\r') cell += c;
    }
    if (cell !== '' || row.length) { row.push(cell); rows.push(row); }
    return rows;
  }

  // ---- Excel ----
  async function unzip(bytes) { // 回傳讀取某個檔案的函式
    const v = new DataView(bytes.buffer, bytes.byteOffset, bytes.length), entries = new Map(), utf8 = new TextDecoder();
    let end = bytes.length - 22;
    while (end >= 0 && v.getUint32(end, true) !== 0x06054b50) end--;
    if (end < 0) throw new ImportError('這個 Excel 檔不完整，請重新匯出或另存一次');
    let p = v.getUint32(end + 16, true);
    for (let n = v.getUint16(end + 10, true); n > 0; n--) {
      const len = v.getUint16(p + 28, true);
      entries.set(utf8.decode(bytes.subarray(p + 46, p + 46 + len)), { method: v.getUint16(p + 10, true), size: v.getUint32(p + 20, true), full: v.getUint32(p + 24, true), at: v.getUint32(p + 42, true) });
      p += 46 + len + v.getUint16(p + 30, true) + v.getUint16(p + 32, true);
    }
    return async (name) => {
      const e = entries.get(name);
      if (!e) return null;
      if (e.full > MAX_BYTES * 5) throw new ImportError('這個 Excel 檔太大了');
      const from = e.at + 30 + v.getUint16(e.at + 26, true) + v.getUint16(e.at + 28, true), body = bytes.subarray(from, from + e.size);
      if (e.method === 0) return utf8.decode(body);
      return new Response(new Blob([body]).stream().pipeThrough(new DecompressionStream('deflate-raw'))).text();
    };
  }
  const unescape = (s) => s.replace(/&(?:#x([0-9a-f]+)|#(\d+)|(\w+));/gi, (all, hex, dec, name) => (hex || dec ? String.fromCodePoint(hex ? parseInt(hex, 16) : Number(dec)) : { amp: '&', lt: '<', gt: '>', quot: '"', apos: "'" }[name] ?? all));
  const texts = (xml) => [...xml.replace(/<rPh[\s\S]*?<\/rPh>/g, '').matchAll(/<t(?:\s[^>]*)?>([\s\S]*?)<\/t>/g)].map((m) => unescape(m[1])).join('');
  const attr = (tag, name) => { const m = tag.match(new RegExp(`(?:^|\\s)${name}="([^"]*)"`)); return m ? unescape(m[1]) : null; };
  function sheetRows(xml, shared) {
    const rows = [];
    for (const [, body] of xml.matchAll(/<row(?:\s[^>]*)?>([\s\S]*?)<\/row>/g)) {
      const row = [];
      for (const [, tag, inner = ''] of body.matchAll(/<c((?:\s[^>]*?)?)(?:\/>|>([\s\S]*?)<\/c>)/g)) {
        const ref = (attr(tag, 'r') || '').replace(/\d+$/, ''), type = attr(tag, 't'), raw = (inner.match(/<v(?:\s[^>]*)?>([\s\S]*?)<\/v>/) || [])[1];
        const col = ref ? [...ref].reduce((n, c) => n * 26 + c.charCodeAt(0) - 64, 0) - 1 : row.length;
        while (row.length < col) row.push(null);
        row[col] = type === 'inlineStr' ? texts(inner) : raw === undefined ? null : type === 's' ? shared[Number(raw)] ?? null : type === 'str' || type === 'd' ? unescape(raw) : type === 'e' ? null : Number(raw);
      }
      rows.push(row);
    }
    return rows;
  }
  async function xlsxTables(bytes) {
    const get = await unzip(bytes), book = await get('xl/workbook.xml'), rels = await get('xl/_rels/workbook.xml.rels');
    if (!book || !rels) throw new ImportError('這不是 Excel 檔（.xlsx）');
    const shared = [...((await get('xl/sharedStrings.xml')) || '').matchAll(/<si>([\s\S]*?)<\/si>/g)].map((m) => texts(m[1]));
    const target = Object.fromEntries([...rels.matchAll(/<Relationship\s([^>]*)>/g)].map(([, tag]) => [attr(tag, 'Id'), attr(tag, 'Target')]));
    const out = [];
    for (const [, tag] of book.matchAll(/<sheet\s([^>]*)>/g)) {
      const path = target[attr(tag, 'r:id')], xml = path && (await get(path[0] === '/' ? path.slice(1) : `xl/${path}`));
      if (xml) out.push(sheetRows(xml, shared));
    }
    return out;
  }

  async function read(bytes) {
    if (bytes.length > MAX_BYTES) throw new ImportError('檔案太大了，請選交易明細的 Excel 或 CSV');
    if (bytes[0] === 0xd0 && bytes[1] === 0xcf) throw new ImportError('不支援舊版 Excel（.xls）或有密碼的檔案，請另存成 .xlsx 或 CSV');
    const zip = bytes[0] === 0x50 && bytes[1] === 0x4b;
    let tables;
    try { tables = zip ? await xlsxTables(bytes) : [csvRows(decode(bytes))]; } catch (err) {
      if (err instanceof ImportError) throw err;
      throw new ImportError('檔案讀不出來，可能已經損壞，請重新匯出一次');
    }
    return build(tables);
  }
  // 同一份明細再匯入一次時開同一筆紀錄，畫過的線才會留著
  function idOf({ trades, opens }) {
    let a = 0x811c9dc5, b = 0x1000193;
    for (const c of JSON.stringify([trades, opens])) { const n = c.codePointAt(0); a = Math.imul(a ^ n, 0x01000193) >>> 0; b = (Math.imul(b, 31) + n) >>> 0; }
    return `import-${a.toString(36)}${b.toString(36)}`;
  }

  return { ImportError, read, build, match, barAt, idOf, csvRows, decode };
})();

if (typeof module !== 'undefined' && module.exports) module.exports = TXIMPORT;
