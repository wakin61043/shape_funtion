/* 手機 App 版的「伺服器」：電腦版由 txreplay/server.py 回應的 /api/…，在這裡改成讀 App 內建的檔案與手機裡的存檔，
   所以 App 不需要網路。AndroidReplay 是 MainActivity 提供的物件（見 Host.java）。要在其他程式之前載入。 */
(() => {
  const native = window.AndroidReplay, PREFS = '_prefs', webFetch = window.fetch.bind(window);
  const json = (data, status = 200) => new Response(JSON.stringify(data), { status, headers: { 'Content-Type': 'application/json' } });
  const read = (name) => { try { return JSON.parse(native.read(name) || 'null'); } catch (_) { return null; } };

  function sessions() { // 每場的摘要，最近的在前
    return JSON.parse(native.names()).filter((id) => id !== PREFS).map((id) => { const s = read(id); return s && s.summary ? { ...s.summary, id } : null; })
      .filter(Boolean).sort((a, b) => String(b.saved).localeCompare(String(a.saved)));
  }
  function api(path, body) {
    if (path === '/api/status') return json({ state: 'ready' });
    if (path === '/api/data') return webFetch('/data/info.json');
    if (path === '/api/minutes') return webFetch('/data/minutes.bin');
    if (path === '/api/prefs') return body === undefined ? json(read(PREFS) || {}) : json({}, native.write(PREFS, body) ? 200 : 500);
    if (path === '/api/sessions') return json(sessions());
    const [, id, action] = path.match(/^\/api\/sessions\/([a-z0-9-]+)(\/delete)?$/) || [];
    if (!id) return json({ error: '找不到' }, 404);
    if (action) return json({}, native.remove(id) ? 200 : 500);
    if (body !== undefined) return json({}, native.write(id, body) ? 200 : 500);
    const saved = read(id);
    return saved ? json(saved) : json({ error: '找不到這場模擬' }, 404);
  }
  window.fetch = async (url, options = {}) => (String(url).startsWith('/api/') ? api(String(url), options.method === 'POST' ? options.body : undefined) : webFetch(url, options));
  window.EventSource = class {}; // 電腦版用來偵測視窗關閉，手機不需要

  let picked = null; // 等使用者選檔
  window.replayHost = {
    openFile: () => new Promise((done) => { picked = done; native.openFile(); }), // {name, bytes}、{error}，取消是 null
    fileOpened(name, base64, error) { // App 選好檔案後呼叫
      const done = picked;
      picked = null;
      if (!done) return;
      if (error) done({ error }); else done(name === null ? null : { name, bytes: Uint8Array.from(atob(base64), (c) => c.charCodeAt(0)) });
    },
    review: (on) => window.replayLayout.review(on),
    playing: (on) => native.keepAwake(on),
    theme: (color, light) => native.bars(color, light),
    saveFile(name, data, type) { // data 是文字或位元組；只能傳字串給 App，所以轉成 base64
      const bytes = typeof data === 'string' ? new TextEncoder().encode(data) : data;
      let binary = '';
      for (let i = 0; i < bytes.length; i += 8192) binary += String.fromCharCode(...bytes.subarray(i, i + 8192));
      const ok = native.saveFile(name, type, btoa(binary)); // 存好後 App 會開分享選單
      window.replay.toast(ok ? `已存到「下載／TXReplay」：${name}` : '匯出失敗，請確認手機還有儲存空間', !ok);
    },
  };
})();
