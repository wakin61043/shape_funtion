/* 交易明細匯出的測試：node --test tests/replay_export.test.js */
const test = require('node:test');
const assert = require('node:assert/strict');
const T = require('../txreplay/web/core.js');
const X = require('../txreplay/web/export.js');

const START = Date.parse('2026-12-01T09:00:00Z') / 60000; // 台北時間 → 分鐘數
const text = (sec, tf) => new Date(sec * 1000).toISOString().slice(0, tf === 'D' ? 10 : 16).replace('T', ' ');

// 買 2 口大台，漲 100 點平倉；再空 1 口小台，漲 50 點停損；最後留 1 口微台多單
function played() {
  const price = [20000, 20100, 20100, 20150, 20150], col = (fn) => Int32Array.from(price, fn);
  const mkt = new T.Market({ t: col((_, i) => START + i), o: col((p) => p), h: col((p) => p), l: col((p) => p), c: col((p) => p), v: col(() => 4) }, {});
  const e = new T.Engine(mkt, { fees: { TX: 50, MTX: 25, TMF: 15 }, tax: 2, slip: 0, marginMode: 'fixed', margin: 100000 }, START);
  const next = () => { for (let i = 0; i < T.STEPS; i++) e.step(); };
  const b = e.broker;
  b.place({ product: 'TX', side: T.BUY, type: 'market', qty: 2 }); next();
  b.flatten('TX'); next();
  b.place({ product: 'MTX', side: T.SELL, type: 'market', qty: 1, sl: 40 }); next();
  b.place({ product: 'TMF', side: T.BUY, type: 'market', qty: 1 });
  b.place({ product: 'TX', side: T.BUY, type: 'limit', qty: 1, price: 19900 });
  b.mark();
  return b;
}
const column = (sheet, title) => { const i = sheet.columns.findIndex((c) => c.title === title); assert.ok(i >= 0, title); return sheet.rows.map((r) => r[i]); };

// 讀回不壓縮的 zip：用目錄找每個檔案，順便核對 CRC
function unzip(bytes) {
  const v = new DataView(bytes.buffer), dec = new TextDecoder(), end = bytes.length - 22, files = {};
  assert.equal(v.getUint32(end, true), 0x06054b50);
  let p = v.getUint32(end + 16, true);
  for (let n = v.getUint16(end + 10, true); n; n--) {
    assert.equal(v.getUint32(p, true), 0x02014b50);
    const size = v.getUint32(p + 24, true), len = v.getUint16(p + 28, true), at = v.getUint32(p + 42, true), name = dec.decode(bytes.subarray(p + 46, p + 46 + len));
    assert.equal(v.getUint32(at, true), 0x04034b50);
    const body = bytes.subarray(at + 30 + len, at + 30 + len + size);
    assert.equal(v.getUint32(p + 16, true), require('node:zlib').crc32 ? require('node:zlib').crc32(body) : v.getUint32(at + 14, true), name);
    files[name] = dec.decode(body);
    p += 46 + len;
  }
  return files;
}

test('明細內容與帳務一致', () => {
  const b = played(), s = X.sheets(b, { name: '練習', blind: false }, text);
  assert.deepEqual(column(s.trades, '商品'), ['大台', '小台']);
  assert.deepEqual(column(s.trades, '多空'), ['多', '空']);
  assert.deepEqual(column(s.trades, '點數'), [100, -50]);
  assert.deepEqual(column(s.trades, '毛損益'), [40000, -2500]);
  const net = column(s.trades, '淨損益');
  assert.deepEqual(net, b.s.trades.map((t) => t.net));
  assert.deepEqual(column(s.trades, '累計淨損益'), [net[0], net[0] + net[1]]);
  assert.deepEqual(column(s.trades, '出場原因'), ['市價平倉', '停損']);
  assert.equal(column(s.fills, '手續費').reduce((x, y) => x + y) , b.s.fee);
  assert.equal(column(s.fills, '期交稅').reduce((x, y) => x + y), b.s.tax);
  assert.deepEqual(column(s.orders, '狀態'), ['全部成交', '全部成交', '全部成交', '委託中']);
  assert.deepEqual(column(s.positions, '商品'), ['微台']);
  assert.equal(column(s.days, '當日權益').at(-1), Math.round(b.account().equity));
  for (const sheet of Object.values(s)) for (const row of sheet.rows) assert.ok(row.length <= sheet.columns.length, sheet.name);
});

test('超過畫面顯示的 300 筆也全部匯出', () => {
  const b = played(), one = b.s.trades[0];
  b.s.trades = Array.from({ length: 1200 }, () => ({ ...one }));
  const s = X.sheets(b, {}, text);
  assert.equal(s.trades.rows.length, 1200);
  assert.equal(column(s.trades, '累計淨損益').at(-1), one.net * 1200);
});

test('Excel 檔：時間是真正的日期、文字有跳脫、每個工作表都在', () => {
  const s = X.sheets(played(), { name: '<A&B>\u0001', blind: false }, text), files = unzip(X.xlsx([s.trades, s.summary]));
  assert.match(files['xl/workbook.xml'], /name="交易明細".*name="績效摘要"/);
  const sheet = files['xl/worksheets/sheet1.xml'];
  const serial = Number(sheet.match(/<c r="B2" s="2"><v>([\d.]+)<\/v>/)[1]);
  assert.equal(Math.round((serial - 25569) * 1440), START); // 進場時間
  assert.match(sheet, /<autoFilter ref="A1:Q3"\/>/);
  assert.match(files['xl/worksheets/sheet2.xml'], /&lt;A&amp;B&gt;</);
  assert.ok(files['[Content_Types].xml'].includes('sheet2.xml') && files['xl/styles.xml']);
});

test('隱藏日期的模擬不會洩漏日期', () => {
  const list = X.sheets(played(), { name: '', blind: true }, () => '第 1 天 09:00');
  const all = Object.values(unzip(X.xlsx(Object.values(list)))).join('') + Object.values(list).map(X.csv).join('');
  assert.ok(all.includes('第 1 天') && !/2026/.test(all) && !/<c r="\w+" s="[23]">/.test(all));
});

test('CSV 與檔名', () => {
  const sheet = { columns: [{ title: '甲' }, { title: '乙' }, { title: '丙' }], rows: [['a"b,c', null, { sec: 0, text: '1970/01/01 00:00' }]] };
  assert.equal(X.csv(sheet), '\ufeff"甲","乙","丙"\r\n"a""b,c","","1970/01/01 00:00"');
  const now = new Date(2026, 11, 26, 9, 5, 7);
  assert.equal(X.fileName({ name: 'a/b:c' }, now), 'TXReplay交易明細_a_b_c_20261226-090507.xlsx');
  assert.equal(X.fileName({}, now), 'TXReplay交易明細_20261226-090507.xlsx');
});
