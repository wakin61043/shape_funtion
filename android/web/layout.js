/* 摺疊手機的版面：依視窗大小與摺疊角度決定 html[data-layout]，樣式在 app.css。
     cover 外螢幕、分割畫面：圖表在上，下單或明細在下
     land  外螢幕橫放：圖表在左，下單或明細在右
     wide  內螢幕攤平：圖表、明細、下單同時顯示
     book  內螢幕半摺、摺痕直的：左半圖表，右半下單，內容不跨摺痕
     table 內螢幕半摺、摺痕橫的（放在桌上）：上半圖表，下半操作
   MainActivity 會呼叫 replayLayout.fold()、keyboard()、back()。 */
(() => {
  const root = document.documentElement, $ = (id) => document.getElementById(id);
  const KEY = 'replay-app-layout';
  let saved = {}, fold = null;
  try { saved = JSON.parse(localStorage.getItem(KEY)) || {}; } catch (_) { /* 沒有就用預設 */ }
  const save = () => { try { localStorage.setItem(KEY, JSON.stringify(saved)); } catch (_) { /* 存不了就下次再調 */ } };

  // ---- 補上手機才有的元件 ----
  const tabs = Object.assign(document.createElement('nav'), { id: 'panes', className: 'seg wide' });
  tabs.setAttribute('aria-label', '下方顯示什麼');
  tabs.innerHTML = '<button type="button" data-pane="trade" data-go="flash">閃電下單</button><button type="button" data-pane="trade" data-go="ticket">一般下單</button><button type="button" data-pane="desk">部位紀錄</button><button type="button" data-pane="none">只看圖</button>';
  document.querySelector('.left').append(tabs);
  const more = Object.assign(document.createElement('button'), { id: 'more', type: 'button', className: 'btn', textContent: '⋯', title: '快轉到指定時間、自動暫停' });
  more.setAttribute('aria-expanded', 'false');
  document.querySelector('.play .speed').after(more);
  more.addEventListener('click', () => more.setAttribute('aria-expanded', String(document.querySelector('.play').classList.toggle('more'))));
  $('dlg-new').append(document.querySelector('footer')); // 主畫面不留版權列，移到開始畫面
  $('next-bar').textContent = '下一根';

  function mark() { // 下單有閃電與一般兩種，跟著下單匣原本的分頁走
    const flash = !$('flash').hidden;
    [...tabs.children].forEach((b) => b.setAttribute('aria-pressed', String(b.dataset.pane === saved.pane && (!b.dataset.go || (b.dataset.go === 'flash') === flash))));
  }
  function setPane(pane) { saved.pane = root.dataset.pane = pane; document.querySelector('.trade').scrollTop = 0; mark(); save(); }
  tabs.addEventListener('click', (e) => {
    const { pane, go } = e.target.dataset;
    if (go) document.querySelector(`#mode [data-mode="${go}"]`).click();
    if (pane) setPane(pane);
  });
  new MutationObserver(mark).observe($('flash'), { attributes: true, attributeFilter: ['hidden'] });

  // ---- 版面 ----
  function apply() {
    const w = window.innerWidth, h = window.innerHeight;
    // 攤平時摺痕不擋畫面，不用避開；半摺時才沿著摺痕分兩半。離邊緣太近（分割畫面）就不管它
    const half = fold && fold.half && fold.start > 240 && (fold.vertical ? w : h) - fold.end > 240;
    root.dataset.layout = half ? (fold.vertical ? 'book' : 'table') : w < 600 ? 'cover' : h < 500 && !root.classList.contains('kb') ? 'land' : 'wide';
    root.style.setProperty('--hinge-a', `${half ? fold.start : 0}px`);
    root.style.setProperty('--hinge-gap', `${half ? fold.end - fold.start : 0}px`);
    head();
  }
  // 桌面模式：圖表高度＝摺痕位置扣掉標題列，操作區才會剛好從摺痕下方開始
  const head = () => root.style.setProperty('--head', `${document.querySelector('.bar').offsetHeight}px`);
  new ResizeObserver(head).observe(document.querySelector('.bar'));
  window.addEventListener('resize', apply);

  // 外螢幕：分隔線調整下方面板的高度（內螢幕用原本的，調整明細高度）
  const setPanel = () => { if (saved.panel) root.style.setProperty('--panel-h', `${saved.panel}px`); };
  $('split').addEventListener('pointerdown', (e) => {
    if (root.dataset.layout !== 'cover' || root.dataset.pane === 'none') return;
    e.stopImmediatePropagation();
    const box = root.dataset.pane === 'desk' ? document.querySelector('.desk') : document.querySelector('.trade'), y = e.clientY, h = box.offsetHeight;
    $('split').setPointerCapture(e.pointerId);
    const move = (ev) => { saved.panel = Math.round(Math.min(window.innerHeight * 0.62, Math.max(150, h + y - ev.clientY))); setPanel(); };
    const up = () => { $('split').removeEventListener('pointermove', move); $('split').removeEventListener('pointerup', up); $('split').removeEventListener('pointercancel', up); save(); };
    $('split').addEventListener('pointermove', move);
    $('split').addEventListener('pointerup', up);
    $('split').addEventListener('pointercancel', up);
  }, true);

  window.replayLayout = {
    review(on) { // 看匯入的明細時沒有下單匣，下方改放列表；離開時恢復原本的
      tabs.querySelector('[data-pane="desk"]').textContent = on ? '明細列表' : '部位紀錄';
      if (on && saved.pane === 'trade') { setPane('desk'); saved.back = 'trade'; save(); }
      if (!on && saved.back) { const pane = saved.back; delete saved.back; setPane(pane); }
    },
    fold(state) { fold = state; apply(); }, // null 或 {half, vertical, start, end}，單位是 CSS px
    keyboard(open) { root.classList.toggle('kb', open); apply(); },
    back() { // 返回鍵：先關對話框、收起繪圖工具；都沒有就回傳 false，由 App 縮到背景
      const dialog = document.querySelector('dialog[open]');
      if (dialog) {
        if (dialog.id === 'dlg-new' && !window.replay.engine) return false;
        dialog.close();
        return true;
      }
      if ($('drawbar').hidden) return false;
      $('draw-toggle').click();
      return true;
    },
  };
  setPane(['trade', 'desk', 'none'].includes(saved.pane) ? saved.pane : 'trade');
  setPanel();
  apply();
})();
