// 讓「加到主畫面」後以獨立 App 方式開啟。行情一定要即時，所以不快取任何東西，全部直接連網。
self.addEventListener('install', () => self.skipWaiting());
self.addEventListener('activate', (e) => e.waitUntil(self.clients.claim()));
self.addEventListener('fetch', () => {});
