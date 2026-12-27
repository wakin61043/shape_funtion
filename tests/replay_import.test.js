/* 匯入交易明細的測試：node --test tests/replay_import.test.js */
const test = require('node:test');
const assert = require('node:assert/strict');
const { deflateRawSync } = require('node:zlib');
const T = require('../txreplay/web/core.js');
const X = require('../txreplay/web/export.js');
const I = require('../txreplay/web/import.js');

const sec = (s) => Date.parse(`${s.replace(' ', 'T')}Z`) / 1000;
const bytes = (s) => new TextEncoder().encode(s);
const label = (t) => new Date(t * 1000).toISOString().slice(0, 16).replace('T', ' ').replaceAll('-', '/');
const read = (s) => I.read(bytes(s));

// 11 點起每分鐘漲 10 點的行情，分批買 2 次、分批賣 2 次，再空 1 口小台，最後留微台多單
function played() {
  const start = Date.parse('2026-12-01T09:00:00Z') / 60000, price = Array.from({ length: 12 }, (_, i) => 20000 + i * 10), col = (fn) => Int32Array.from(price, fn);
  const mkt = new T.Market({ t: col((_, i) => start + i), o: col((p) => p), h: col((p) => p), l: col((p) => p), c: col((p) => p), v: col(() => 4) }, {});
  const e = new T.Engine(mkt, { slip: 0, marginMode: 'fixed', margin: 1000 }, start), b = e.broker, next = () => { for (let i = 0; i < T.STEPS; i++) e.step(); };
  const go = (product, side, qty) => { b.place({ product, side, type: 'market', qty }); next(); };
  go('TX', 1, 1); go('TX', 1, 2); go('TX', -1, 1); go('TX', -1, 3); go('TX', 1, 1); go('MTX', -1, 1); b.flatten('MTX'); go('TMF', 1, 2);
  return { b, mkt };
}
const same = (got, want) => assert.deepEqual(got.map((t) => [t.product, t.side, t.qty, t.t0, t.t1, t.entry, t.exit, t.net]), want.map((t) => [t.product, t.side, t.qty, t.t0, t.t1, Math.round(t.entry * 100) / 100, t.exit, t.net]));
const sorted = (l) => [...l].sort((a, b) => a.t0 - b.t0 || a.t1 - b.t1);

test('匯出的 Excel 讀回來，每筆進出場都一樣', async () => {
  const { b, mkt } = played(), s = X.sheets(b, {}, label), got = await I.read(X.xlsx(Object.values(s)));
  same(got.trades, sorted(b.s.trades));
  assert.equal(got.gross, false);
  assert.equal(got.skipped, 0);
  assert.deepEqual(got.trades[0].adds.map((a) => [a.price, a.qty]), [[20000, 1], [20010, 2]]); // 分批進場的兩個點
  assert.deepEqual(got.opens.map((o) => [o.product, o.side, o.qty, o.t1]), [['TMF', 1, 2, undefined]]);
  const m = I.match(got, mkt);
  assert.deepEqual([m.trades.length, m.outside, m.off], [got.trades.length, 0, 0]);
});

test('只有成交紀錄時自己配對，損益與模擬帳務一致', async () => {
  const { b } = played(), s = X.sheets(b, {}, label);
  same((await I.read(X.xlsx([s.fills]))).trades, sorted(b.s.trades));
  const csv = await read(X.csv(s.fills)); // CSV 的時間只到分鐘
  assert.deepEqual(csv.trades.map((t) => t.net), sorted(b.s.trades).map((t) => t.net));
  assert.deepEqual((await read(X.csv(s.trades))).trades.map((t) => [t.entry, t.exit]), sorted(b.s.trades).map((t) => [Math.round(t.entry * 100) / 100, t.exit]));
});

test('自己整理的 CSV：反手、沒有費用、Big5、前面有說明列', async () => {
  const got = await read('time,product,side,price,lots\n2026-06-09 08:55,大台,B,22000,1\n2026-06-09 09:05,大台,S,22050,2\n2026-06-09 21:10:30,大台,B,22010,1\n');
  assert.deepEqual(got.trades.map((t) => [t.side, t.qty, t.points, t.net]), [[1, 1, 50, 10000], [-1, 1, 40, 8000]]);
  assert.equal(got.gross, true);
  assert.equal(got.trades[1].t1, sec('2026-06-09 21:10:30'));
  // 「帳號,123」「成交日期,成交時間,商品,買賣,口數,成交價」以 Big5 編碼
  const big5 = Uint8Array.from(Buffer.from('b162b8b92c3132330aa6a8a5e6a4e9b4c12caaa6a8a5e6aec9b6a10a', 'hex'));
  assert.ok(I.decode(big5).startsWith('帳號,123'));
  const broker = await read('帳號,123\n\n成交日期,成交時間,商品名稱,買賣別,口數,成交價\n2026/6/9,上午 08:55:01,微型臺指06,買進,1,"22,000"\n2026/6/9,下午 01:05:00,微型臺指06,賣出,1,"21,990"\n合計,,,,,\n');
  assert.deepEqual(broker.trades.map((t) => [t.product, t.t0, t.t1, t.net]), [['TMF', sec('2026-06-09 08:55:01'), sec('2026-06-09 13:05:00'), -100]]);
});

// 用 Excel 另存之後的樣子：有壓縮、文字放在 sharedStrings、日期是數字
function excel(rows) {
  const strings = [], cell = (v, c, r) => (v === null ? `<c r="${String.fromCharCode(65 + c)}${r}" s="1"/>` : typeof v === 'number' ? `<c r="${String.fromCharCode(65 + c)}${r}"><v>${v}</v></c>` : `<c r="${String.fromCharCode(65 + c)}${r}" t="s"><v>${strings.push(v) - 1}</v></c>`);
  const sheet = `<worksheet><sheetData>${rows.map((row, r) => `<row r="${r + 1}" spans="1:9">${row.map((v, c) => cell(v, c, r + 1)).join('')}</row>`).join('')}</sheetData></worksheet>`;
  const files = { 'xl/workbook.xml': '<workbook><sheets><sheet name="a&amp;b" sheetId="1" r:id="rId3"/></sheets></workbook>', 'xl/_rels/workbook.xml.rels': '<Relationships><Relationship Target="worksheets/sheet1.xml" Id="rId3"/></Relationships>', 'xl/worksheets/sheet1.xml': sheet, 'xl/sharedStrings.xml': `<sst>${strings.map((s) => `<si><r><t>${s.slice(0, 1)}</t></r><r><t xml:space="preserve">${s.slice(1)}</t></r></si>`).join('')}</sst>` };
  const parts = [], index = [];
  let at = 0;
  for (const [name, body] of Object.entries(files)) {
    const n = Buffer.from(name), raw = Buffer.from(body), z = deflateRawSync(raw), head = Buffer.alloc(30), dir = Buffer.alloc(46);
    head.writeUInt32LE(0x04034b50, 0); head.writeUInt16LE(8, 8); head.writeUInt16LE(n.length, 26);
    dir.writeUInt32LE(0x02014b50, 0); dir.writeUInt16LE(8, 10); dir.writeUInt32LE(z.length, 20); dir.writeUInt32LE(raw.length, 24); dir.writeUInt16LE(n.length, 28); dir.writeUInt32LE(at, 42);
    parts.push(head, n, z); index.push(dir, n); at += 30 + n.length + z.length;
  }
  const end = Buffer.alloc(22), dir = Buffer.concat(index);
  end.writeUInt32LE(0x06054b50, 0); end.writeUInt16LE(4, 10); end.writeUInt32LE(dir.length, 12); end.writeUInt32LE(at, 16);
  return new Uint8Array(Buffer.concat([...parts, dir, end]));
}
test('用 Excel 編輯後另存的檔案也讀得懂', async () => {
  const day = (s) => sec(s) / 86400 + 25569;
  const got = await I.read(excel([['進場時間', '出場時間', '備註', '商品', '多空', '口數', '進場價', '出場價', '淨損益'], [day('2026-06-09 08:45'), day('2026-06-09 09:06:40'), null, '小台', '空', 2, 22221, 22200, 1900]]));
  assert.deepEqual(got.trades.map((t) => [t.t0, t.t1, t.side, t.points, t.net]), [[sec('2026-06-09 08:45'), sec('2026-06-09 09:06:40'), -1, 21, 1900]]);
});

test('讀不懂的檔案說得出原因', async () => {
  const bad = (data, why) => assert.rejects(() => (typeof data === 'string' ? read(data) : I.read(data)), (e) => e instanceof I.ImportError && why.test(e.message));
  await bad('a,b\n1,2\n', /找不到交易明細/);
  await bad('', /找不到交易明細/);
  await bad('時間,商品,買賣,口數,成交價\n第 1 天 09:00,大台,買,1,20000\n', /隱藏日期/);
  await bad('時間,商品,買賣,口數,成交價\n2026/06/09 09:00,00631L,買,1,30\n', /1 列都讀不懂/);
  await bad(Uint8Array.of(0x50, 0x4b, 3, 4, 0, 0), /不完整/);
  await bad(Uint8Array.of(0xd0, 0xcf, 0x11, 0xe0), /舊版 Excel/);
});

test('對到行情：範圍外的拿掉，價格差太多會提醒；重複匯入是同一筆紀錄', async () => {
  const { mkt } = played(), row = (t, p) => `${t},大台,B,${p},1\n${t},大台,S,${p},1\n`;
  const data = await read(`time,product,side,price,lots\n${row('2020-01-02 09:00', 12000)}${row('2026-12-01 09:03', 20030)}${row('2026-12-01 09:05', 23000)}`);
  const m = I.match(data, mkt);
  assert.deepEqual([m.trades.length, m.outside, m.off], [2, 1, 1]);
  assert.equal(I.idOf(data), I.idOf(JSON.parse(JSON.stringify(data))));
  assert.notEqual(I.idOf(data), I.idOf(m));
  assert.match(I.idOf(data), /^[a-z0-9][a-z0-9-]{0,39}$/);
});
