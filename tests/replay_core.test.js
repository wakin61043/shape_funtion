/* 歷史模擬交易核心的測試：node --test tests/replay_core.test.js */
const test = require('node:test');
const assert = require('node:assert/strict');
const T = require('../txreplay/web/core.js');

const { BUY, SELL } = T;
const at = (text) => Date.parse(text.replace(' ', 'T') + ':00Z') / 60000; // 台北時間 → 分鐘數
const FREE = { fees: { TX: 0, MTX: 0, TMF: 0 }, tax: 0, slip: 0, marginMode: 'fixed', margin: 100000 };

// rows：[時間, 開, 高, 低, 收, 量]
function market(rows, info = {}, dayOnly = false) {
  const col = (k) => Int32Array.from(rows, (r) => r[k]);
  return new T.Market({ t: col(0), o: col(1), h: col(2), l: col(3), c: col(4), v: col(5) }, info, dayOnly);
}
function flat(start, count, price = 20000) { // 連續 count 分鐘不動的 K
  return Array.from({ length: count }, (_, i) => [at(start) + i, price, price, price, price, 4]);
}
const run = (e, n) => { for (let i = 0; i < n; i++) e.step(); };
// 目前價 20000，下一分鐘走 bar 這根
function scene(bar, cfg = {}, place = () => {}) {
  const start = at('2026-12-01 09:00');
  const e = new T.Engine(market([[start, 20000, 20000, 20000, 20000, 4], [start + 1, ...bar, 4], [start + 2, bar[3], bar[3], bar[3], bar[3], 4]]), { ...FREE, ...cfg }, start);
  place(e.broker);
  run(e, 7); // 走到第二根收盤
  return e.broker;
}

test('盤別、交易日與結算日', () => {
  assert.equal(new Date(T.thirdWednesday(2026, 11) * 86400000).toISOString().slice(0, 10), '2026-12-16');
  const rows = [
    ...flat('2026-12-11 13:40', 5), // 週五日盤
    ...flat('2026-12-11 23:59', 2), // 週五夜盤跨午夜
    ...flat('2026-12-15 08:45', 3), // 週一休市 → 夜盤算週二
    ...flat('2026-12-16 13:28', 2), ...flat('2026-12-16 15:00', 3),
  ];
  const m = market(rows);
  assert.deepEqual(m.sessions.map((s) => [s.night, s.b - s.a]), [[false, 5], [true, 2], [false, 3], [false, 2], [true, 3]]);
  assert.equal(m.sessions[1].start, at('2026-12-11 15:00'));
  assert.equal(m.sessions[1].day * T.DAY, at('2026-12-15 00:00'));
  assert.equal(m.sessions[4].day * T.DAY, at('2026-12-17 00:00')); // 後面沒資料：下一個平日
  assert.deepEqual([...m.settle.keys()], [12]); // 結算日 13:30 之後的第一根＝夜盤開盤
  assert.equal(market(rows, {}, true).sessions.every((s) => !s.night), true);
});

test('結算日遇休市順延', () => {
  const m = market([...flat('2026-12-15 08:45', 2), ...flat('2026-12-17 08:45', 2), ...flat('2026-12-17 15:00', 1)]);
  assert.deepEqual([...m.settle.values()].map((d) => d * T.DAY), [at('2026-12-17 00:00')]);
});

test('K 線合成：以開盤時間切段，逐步合成與一次重建相同，不會看到未來', () => {
  let p = 20000, seed = 5;
  const rnd = () => ((seed = (seed * 1103515245 + 12345) % 2147483648) / 2147483648) * 40 - 20;
  const rows = [];
  for (const [start, count] of [['2026-12-01 08:45', 300], ['2026-12-01 15:00', 840], ['2026-12-02 08:45', 300]]) {
    for (let i = 0; i < count; i++) {
      const o = p, c = Math.round(p + rnd());
      rows.push([at(start) + i, o, Math.max(o, c) + 3, Math.min(o, c) - 3, c, 8]);
      p = c;
    }
  }
  const m = market(rows, { daily: { regular: [['2026-11-30', 1, 5, 1, 4, 10]], night: [['2026-11-30', 2, 9, 2, 1, 7]] } });
  const cols = (s) => [s.t, s.o, s.h, s.l, s.c, s.v];
  for (const tf of [1, 5, 10, 60, 'D']) {
    const live = new T.Series(m, tf);
    live.rebuild(0, 0);
    let i = 0, k = 0, jump = 1;
    while (i < m.n - 1) {
      k += jump; i += Math.floor(k / 4); k %= 4; jump = (jump % 7) + 1;
      if (i >= m.n) { i = m.n - 1; k = 3; }
      live.advance(i, k);
      if (i % 97 === 0 || i > m.n - 3) {
        const fresh = new T.Series(m, tf);
        fresh.rebuild(i, k, 1e6);
        assert.deepEqual(cols(live), cols(fresh), `tf ${tf} i ${i} k ${k}`);
        assert.equal(live.c.at(-1), m.path(i)[k]);
      }
    }
  }
  const sixty = new T.Series(m, 60);
  sixty.rebuild(m.n - 1, 3, 1e6);
  assert.equal(sixty.length, 5 + 14 + 5);
  assert.equal(sixty.t[4], at('2026-12-01 12:45'));
  assert.equal(sixty.v[0], 480);
  const day = new T.Series(m, 'D');
  day.rebuild(m.n - 1, 3);
  assert.deepEqual([day.o[0], day.h[0], day.l[0], day.c[0], day.v[0]], [2, 9, 1, 4, 17]); // 夜盤先、日盤後
  assert.equal(day.length, 3);
  const dayOnly = new T.Series(m, 'D', false);
  dayOnly.rebuild(m.n - 1, 3);
  assert.equal(dayOnly.o[2], m.o[1140]);
});

test('均線與指標：逐步更新與整批計算相同', () => {
  const rows = [];
  for (let i = 0; i < 300; i++) { const c = 20000 + Math.round(200 * Math.sin(i / 9)) + i; rows.push([at('2026-12-01 08:45') + i, c - 5, c + 9, c - 9, c, 4]); }
  const m = market(rows), cfg = { supertrend: { period: 10, mult: 3, rma: true }, mcginley: { period: 14 } };
  const s = new T.Series(m, 1);
  s.rebuild(0, 0);
  const ind = new T.Indicators(s, cfg);
  for (let i = 0; i < 300; i++) for (let k = 0; k < 4; k++) ind.update(s.advance(i, k));
  const all = new T.Indicators(s, cfg);
  assert.deepEqual(ind.st, all.st);
  assert.deepEqual(ind.mg, all.mg);
  assert.equal(ind.ma(3, 5), null);
  assert.ok(Math.abs(ind.ma(299, 5) - (m.c.slice(295).reduce((a, b) => a + b) / 5)) < 1e-6);
  assert.ok(ind.st.trend.includes(1) && ind.st.trend.includes(-1));
});

test('市價單：滑價、手續費、期交稅與損益', () => {
  const b = scene([20000, 20100, 20000, 20100], { fees: { TX: 50 }, tax: 2, slip: 2 }, (x) => x.place({ side: BUY, type: 'market', qty: 2 }));
  assert.equal(b.s.positions.TX.avg, 20002);
  const tax = Math.round((20002 * 200 * 2 * 2) / 100000);
  assert.equal(b.s.balance, 1000000 - 100 - tax);
  assert.equal(b.account().unrealized, 98 * 200 * 2);
  b.flatten('TX');
  const tax2 = Math.round((20098 * 200 * 2 * 2) / 100000);
  assert.equal(b.s.balance, 1000000 + 96 * 400 - 200 - tax - tax2);
  assert.equal(b.s.trades[0].net, 96 * 400 - 200 - tax - tax2);
  assert.equal(b.s.today.net, b.s.trades[0].net);
  assert.equal(b.s.positions.TX, undefined);
});

test('限價單要穿過才成交；設定碰到就成交', () => {
  const limit = (x) => x.place({ side: BUY, type: 'limit', qty: 1, price: 19950 });
  assert.equal(scene([20000, 20010, 19950, 20005], {}, limit).working.length, 1);
  assert.equal(scene([20000, 20010, 19949, 20005], {}, limit).s.positions.TX.avg, 19950);
  assert.equal(scene([20000, 20010, 19950, 20005], { touchFill: true }, limit).s.positions.TX.avg, 19950);
  // 限價高於現價＋滑價：立刻成交在較好的價格；剛好掛在現價則要等
  const at = (price, cfg) => scene([20000, 20000, 20000, 20000], { slip: 2, ...cfg }, (x) => x.place({ side: BUY, type: 'limit', qty: 1, price }));
  assert.equal(at(20010).s.positions.TX.avg, 20002);
  assert.equal(at(20000).working.length, 1);
  assert.equal(at(20000, { touchFill: true }).s.positions.TX.avg, 20000);
});

test('觸價單與跳空', () => {
  const stop = (x) => x.place({ side: SELL, type: 'stop', qty: 1, price: 19950 });
  assert.equal(scene([20000, 20000, 19940, 19990], { slip: 1 }, stop).s.positions.TX.avg, 19949);
  assert.equal(scene([19900, 19990, 19890, 19950], { slip: 1 }, stop).s.positions.TX.avg, 19899); // 跳空：成交在開盤價
  assert.throws(() => scene([20000, 20000, 20000, 20000], {}, (x) => x.place({ side: BUY, type: 'stop', qty: 1, price: 19950 })), T.OrderError);
});

test('IOC／FOK 不能立即成交就取消；只平倉', () => {
  const b = scene([20000, 20000, 20000, 20000], {}, (x) => {
    assert.equal(x.place({ side: BUY, type: 'limit', qty: 1, price: 19990, tif: 'IOC' }).status, 'cancelled');
    assert.throws(() => x.place({ side: SELL, type: 'market', qty: 1, closeOnly: true }), T.OrderError);
    x.place({ side: BUY, type: 'market', qty: 1 });
    x.place({ side: SELL, type: 'market', qty: 5, closeOnly: true });
  });
  assert.deepEqual(b.s.positions, {});
});

test('停利停損：依碰到的先後，同一分鐘停利後還會碰停損就當停損', () => {
  const long = (x) => x.place({ side: BUY, type: 'market', qty: 1, tp: 50, sl: 30 });
  // 收紅先低後高：先碰停損
  let b = scene([20000, 20060, 19960, 20055], {}, long);
  assert.equal(b.s.trades[0].exit, 19970);
  assert.equal(b.s.trades[0].reason, '停損');
  // 收黑先高後低：停利在前，但後面會碰停損 → 停損
  b = scene([20000, 20060, 19960, 19965], {}, long);
  assert.equal(b.s.trades[0].reason, '停損');
  // 沒有碰到停損：停利
  b = scene([20000, 20060, 19980, 19990], {}, long);
  assert.equal(b.s.trades[0].exit, 20050);
  assert.equal(b.s.trades[0].mfe, 51);
});

test('同一段走勢裡成交後，新部位的停損接著判斷', () => {
  const b = scene([20000, 20000, 19900, 19990], {}, (x) => x.place({ side: BUY, type: 'limit', qty: 1, price: 19950, sl: 20 }));
  assert.equal(b.s.trades[0].entry, 19950);
  assert.equal(b.s.trades[0].exit, 19930);
});

test('移動停損', () => {
  const b = scene([20000, 20100, 20000, 20040], {}, (x) => x.place({ side: BUY, type: 'market', qty: 1, trail: 40 }));
  assert.equal(b.s.trades[0].exit, 20060);
  assert.equal(b.s.trades[0].reason, '移動停損');
});

test('反手、部位計算與多商品', () => {
  const b = scene([20000, 20000, 20000, 20000], {}, (x) => {
    x.place({ side: BUY, type: 'market', qty: 2 });
    x.reverse('TX');
    x.place({ product: 'MTX', side: BUY, type: 'market', qty: 4 });
  });
  assert.equal(b.signed('TX'), -2);
  assert.equal(b.signed('MTX'), 4);
  assert.equal(b.account().used, 200000 + 100000);
});

test('保證金：不足不能下單，掛單會占用', () => {
  scene([20000, 20000, 20000, 20000], { capital: 250000 }, (x) => {
    assert.throws(() => x.place({ side: BUY, type: 'market', qty: 3 }), /保證金不足/);
    x.place({ side: BUY, type: 'limit', qty: 2, price: 19900 });
    assert.equal(x.account().available, 50000);
    assert.throws(() => x.place({ side: BUY, type: 'market', qty: 1 }), /保證金不足/);
    x.place({ side: SELL, type: 'limit', qty: 2, price: 20100 }); // 反方向不用再加
    assert.equal(x.account().available, 50000);
  });
});

test('虧損過大：追繳通知與代為沖銷', () => {
  const buy = (x) => x.place({ side: BUY, type: 'market', qty: 1 });
  let b = scene([20000, 20000, 19850, 19850], { capital: 100000 }, buy);
  assert.ok(b.s.called && b.s.positions.TX);
  b = scene([20000, 20000, 19600, 19600], { capital: 100000 }, buy);
  assert.equal(b.s.trades[0].reason, '代為沖銷');
  assert.equal(b.s.maxdd, 80000);
});

test('當時公告的保證金', () => {
  assert.equal(T.announcedMargin(at('2024-01-02 09:00')), 167000);
  assert.equal(T.announcedMargin(at('2026-08-12 13:00')), 636000);
  assert.equal(T.announcedMargin(at('2026-08-12 15:00')), 701000);
  const b = new T.Broker({});
  b.time = at('2026-08-13 09:00') * 60;
  assert.equal(b.maintOf('TX'), 538000); // 期交所公告的維持保證金
  assert.equal(b.marginOf('MTX'), 175250);
});

test('收盤：委託失效；每日結帳', () => {
  const m = market([...flat('2026-12-01 13:43', 2), ...flat('2026-12-01 15:00', 2, 20100)]);
  const e = new T.Engine(m, FREE, 0);
  e.broker.place({ side: BUY, type: 'market', qty: 1 });
  e.broker.place({ side: SELL, type: 'limit', qty: 1, price: 20200 });
  run(e, 8);
  assert.equal(e.broker.s.orders[1].status, 'expired');
  assert.equal(e.broker.s.days.length, 1);
  assert.equal(e.broker.s.days[0].end, 1000000);
  assert.equal(e.broker.account().equity, 1020000);
});

test('掛單在開盤跳空有利時成交在開盤價', () => {
  const b = new T.Broker(FREE);
  b.last = 20000;
  b.place({ side: BUY, type: 'limit', qty: 1, price: 19950 });
  b.jump(19900, true);
  assert.equal(b.s.positions.TX.avg, 19900);
});

test('查比已載入更早的時間在第幾根（繪圖用）', () => {
  const rows = [];
  for (const day of ['01', '02', '03']) rows.push(...flat(`2026-12-${day} 08:45`, 300), ...flat(`2026-12-${day} 15:00`, 840));
  const m = market(rows), all = new T.Series(m, 5), part = new T.Series(m, 5);
  all.rebuild(m.n - 1, 3, 1e6); part.rebuild(m.n - 1, 3, 60);
  const cut = all.length - part.length, asks = [at('2026-12-01 08:47'), at('2026-12-02 03:13'), at('2026-12-01 14:20'), at('2026-11-30 10:00')];
  assert.ok(cut > 200);
  const found = part.locate(asks);
  assert.equal(found[3], null); // 比全部資料還早
  asks.slice(0, 3).forEach((t, k) => {
    const [off, bar] = found[k], i = all.t.findLastIndex((x) => x <= t);
    assert.deepEqual([cut + off, bar], [i, all.t[i]]);
  });
});

test('收盤前自動平倉', () => {
  const e = new T.Engine(market([...flat('2026-12-01 13:43', 2), ...flat('2026-12-01 15:00', 1)]), { ...FREE, autoFlat: true }, 0);
  e.broker.place({ side: SELL, type: 'market', qty: 1 });
  run(e, 7);
  assert.equal(e.broker.s.trades[0].reason, '收盤平倉');
});

test('到期結算與自動轉倉', () => {
  const m = market([...flat('2026-12-15 08:45', 1), ...flat('2026-12-16 13:28', 2), ...flat('2026-12-16 15:00', 2, 20080)]);
  const go = (cfg) => {
    const e = new T.Engine(m, { ...FREE, ...cfg }, at('2026-12-16 13:28'));
    e.broker.place({ side: BUY, type: 'market', qty: 1, tp: 300, sl: 100 });
    run(e, 8);
    return e.broker;
  };
  let b = go({});
  assert.deepEqual(b.s.positions, {});
  assert.equal(b.s.trades[0].exit, 20000); // 用到期前的價格，不是新合約的價格
  b = go({ autoRoll: true });
  assert.deepEqual([b.s.positions.TX.avg, b.s.positions.TX.tp, b.s.positions.TX.sl], [20080, 20380, 19980]);
  assert.equal(b.s.balance, 1000000); // 轉倉價差不算損益
});

test('結算日 13:30 的收盤那根仍是舊合約，夜盤才轉倉', () => {
  // 富果有些結算日（如 2025-09-17）把收盤成交另列一根 13:30
  const m = market([...flat('2026-12-16 13:28', 3), ...flat('2026-12-16 15:00', 2, 20080)]);
  assert.deepEqual([...m.settle.keys()], [3]);
  const go = (cfg, wait) => {
    const e = new T.Engine(m, { ...FREE, ...cfg }, at('2026-12-16 13:28'));
    run(e, wait);
    e.broker.place({ side: BUY, type: 'market', qty: 1 });
    run(e, 13 - wait);
    return e.broker;
  };
  let b = go({ autoRoll: true }, 0);
  assert.equal(b.s.positions.TX.avg, 20080);
  assert.equal(b.s.balance, 1000000);
  b = go({}, 9); // 在 13:30 那根建倉，也要到期結算
  assert.deepEqual(b.s.positions, {});
  assert.equal(b.s.trades[0].exit, 20000);
});

test('存檔後接續，結果與一路跑完相同', () => {
  const rows = [];
  let p = 20000;
  for (let i = 0; i < 200; i++) { const c = p + ((i * 37) % 41) - 20; rows.push([at('2026-12-01 08:45') + i, p, Math.max(p, c) + 6, Math.min(p, c) - 6, c, 4]); p = c; }
  const m = market(rows), start = at('2026-12-01 09:00');
  const a = new T.Engine(m, FREE, start);
  a.broker.place({ side: BUY, type: 'market', qty: 1, trail: 60, tp: 500 });
  a.broker.place({ side: SELL, type: 'limit', qty: 2, price: a.price + 45, sl: 50 });
  run(a, 41);
  const b = new T.Engine(m, {}, 0, JSON.parse(JSON.stringify(a.save())));
  b.broker.cfg = a.broker.cfg;
  run(a, 500); run(b, 500);
  assert.deepEqual(b.broker.s, a.broker.s);
  assert.ok(a.broker.s.trades.length);
  assert.ok(T.stats(a.broker).all.count);
});

test('走到資料盡頭會停', () => {
  const e = new T.Engine(market(flat('2026-12-01 08:45', 2)), FREE, 0);
  run(e, 7);
  assert.equal(e.ended, true);
  assert.equal(e.step(), false);
});

test('只有 5 分 K 的月份', () => {
  const m = market([[at('2026-10-01 08:45'), 1, 1, 1, 1, 1], [at('2026-11-02 08:45'), 1, 1, 1, 1, 1]], { coarse: ['2026-10'] });
  assert.deepEqual([m.span(0), m.span(1)], [5, 1]);
});
