// 极简 service worker：缓存壳资源，离线可看上次数据。
const CACHE = 'family-finance-v1';
const SHELL = ['./index.html', './manifest.json', './icon.svg'];

self.addEventListener('install', e => {
  e.waitUntil(caches.open(CACHE).then(c => c.addAll(SHELL)).then(() => self.skipWaiting()));
});
self.addEventListener('activate', e => {
  e.waitUntil(caches.keys().then(ks => Promise.all(ks.filter(k => k !== CACHE).map(k => caches.delete(k)))));
});
self.addEventListener('fetch', e => {
  const url = new URL(e.request.url);
  // data.json 走网络优先（拿最新），失败回退缓存
  if (url.pathname.endsWith('data.json')) {
    e.respondWith(fetch(e.request).then(r => {
      const cp = r.clone(); caches.open(CACHE).then(c => c.put(e.request, cp)); return r;
    }).catch(() => caches.match(e.request)));
    return;
  }
  // 其余壳资源缓存优先
  e.respondWith(caches.match(e.request).then(r => r || fetch(e.request)));
});
