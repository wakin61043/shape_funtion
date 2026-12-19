/* 螢幕恆亮：用 Screen Wake Lock API 讓看盤時螢幕不會自動變暗、鎖定。
   這是裝置自己的偏好（手機要、電腦不一定要），所以存在這台裝置的瀏覽器（localStorage），不跟其他裝置同步。
   切到別的 App 或關掉螢幕時系統會自動解除，回到畫面時再重新要求。 */
(() => {
  const KEY = 'txchart-wake';
  const box = document.getElementById('panel-screen');
  const supported = 'wakeLock' in navigator;
  let want = false;
  try { want = localStorage.getItem(KEY) === '1'; } catch (_) {}
  let lock = null;
  let pending = false;
  let error = '';

  async function acquire() {
    if (!want || !supported || lock || pending || document.visibilityState !== 'visible') return;
    pending = true;
    try {
      const l = await navigator.wakeLock.request('screen');
      if (!want) { l.release().catch(() => {}); return; } // 等待途中被關掉
      lock = l;
      error = '';
      l.addEventListener('release', () => { if (lock === l) lock = null; render(); });
    } catch (e) {
      // 例如省電模式、或瀏覽器要求先有使用者操作；下次回到畫面或點畫面時再試
      error = e && e.name === 'NotAllowedError' ? '系統暫時不允許（可能是省電模式），點一下畫面或回到前景會再試' : `無法啟用：${(e && e.message) || e}`;
    } finally {
      pending = false;
      render();
    }
  }
  async function release() {
    const l = lock;
    lock = null;
    if (l) { try { await l.release(); } catch (_) {} }
    render();
  }

  document.addEventListener('visibilitychange', () => { if (document.visibilityState === 'visible') acquire(); });
  // 有些瀏覽器第一次要求需要使用者操作；之後任一次點擊時補要求
  document.addEventListener('pointerdown', () => { if (want && !lock) acquire(); }, { passive: true });

  function statusText() {
    if (!want) return '';
    if (!supported) {
      return window.isSecureContext
        ? '這個瀏覽器不支援螢幕恆亮；iPhone 請更新到最新 iOS，Android 請用新版 Chrome'
        : '瀏覽器只允許 https 網址或本機程式使用螢幕恆亮';
    }
    if (lock) return '螢幕恆亮中（切到別的 App 時系統會暫停，回來自動恢復）';
    return error || '啟用中…';
  }

  const el = (tag, props = {}, ...kids) => { const e = Object.assign(document.createElement(tag), props); e.append(...kids); return e; };
  function render() {
    if (!box) return;
    box.innerHTML = '';
    const cb = el('input', { type: 'checkbox', id: 'wake-on', checked: want });
    cb.addEventListener('change', () => {
      want = cb.checked;
      try { localStorage.setItem(KEY, want ? '1' : '0'); } catch (_) {}
      error = '';
      if (want) acquire(); else release();
      render();
    });
    const status = statusText();
    const sec = el('section', { className: 'mod' });
    sec.append(
      el('div', { className: 'mod-head' }, el('strong', { textContent: '螢幕' })),
      el('div', { className: 'field bool' }, cb, el('label', { htmlFor: 'wake-on', textContent: '螢幕恆亮' }),
        el('div', { className: 'help', textContent: '開著看盤畫面時螢幕不自動變暗或鎖定。只對這台裝置有效，會比較耗電' }),
        status ? el('div', { className: 'help wake-status' + (lock ? ' on' : ''), textContent: status, role: 'status' }) : ''),
    );
    box.append(sec);
  }

  render();
  acquire();
  window.txchart && (window.txchart.wakeLock = { get active() { return !!lock; }, get want() { return want; } });
})();
