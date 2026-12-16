const CACHE_NAME    = 'telugu-kathalu-v9';
const RUNTIME_CACHE = 'telugu-kathalu-runtime-v9';

const PRECACHE_ASSETS = [
  '/static/style.css',
  '/static/hero-bg.webp',
  '/static/icon-192.png',
  '/static/icon-512.png',
];

// ── INSTALL ──────────────────────────────────────────────────────────────────
self.addEventListener('install', event => {
  event.waitUntil(
    caches.open(CACHE_NAME)
      .then(cache => cache.addAll(PRECACHE_ASSETS))
      .then(() => self.skipWaiting())
  );
});

// ── ACTIVATE: clean up old caches ────────────────────────────────────────────
self.addEventListener('activate', event => {
  event.waitUntil(
    caches.keys().then(keys =>
      Promise.all(
        keys
          .filter(k => k !== CACHE_NAME && k !== RUNTIME_CACHE)
          .map(k => caches.delete(k))
      )
    ).then(() => self.clients.claim())
  );
});

// ── FETCH ────────────────────────────────────────────────────────────────────
self.addEventListener('fetch', event => {
  const { request } = event;
  const url = new URL(request.url);

  // Only handle same-origin requests
  if (url.origin !== location.origin || request.method !== 'GET') return;

  // Never intercept HTML page navigations — let the browser fetch them directly.
  // This prevents ERR_FAILED on page links and keeps HTML always fresh.
  if (request.mode === 'navigate') return;

  const path = url.pathname;

  // JSON — network first, so withdrawn or corrected content is not kept stale.
  if (path === '/stories/index.json' || path === '/categories.json' || /^\/stories\/\d{8}_\d{6}\/story\.json$/.test(path)) {
    event.respondWith(networkFirstJSON(request));
    return;
  }

  // Audio — cache-first (large files, rarely change)
  if (path.endsWith('.mp3')) {
    event.respondWith(cacheFirst(request, RUNTIME_CACHE));
    return;
  }

  // Images — cache-first
  if (path.match(/\.(jpg|jpeg|png|webp|svg)$/i)) {
    event.respondWith(cacheFirst(request, RUNTIME_CACHE));
    return;
  }

  // Cache only public CSS/JS/icons; leave other paths to the network.
  if (/^\/static\/.*\.(css|js|ico)$/.test(path)) event.respondWith(cacheFirst(request, CACHE_NAME));
});

// ── STRATEGIES ───────────────────────────────────────────────────────────────
// Use the latest JSON online; cached content is an offline fallback.
async function networkFirstJSON(request) {
  const cached = await caches.match(request);
  const fetchPromise = fetch(request, { cache: 'no-cache' }).then(async response => {
    if (response.ok) {
      const cache = await caches.open(RUNTIME_CACHE);
      await cache.put(request, response.clone());
      const keys = await cache.keys();
      for (const key of keys.slice(0, Math.max(0, keys.length - 200))) await cache.delete(key);
    } else if (response.status === 404 || response.status === 410) {
      const cache = await caches.open(RUNTIME_CACHE);
      await cache.delete(request);
    }
    return response;
  }).catch(() => null);
  return await fetchPromise || cached || new Response('{}', {
    headers: { 'Content-Type': 'application/json' }
  });
}

async function cacheFirst(request, cacheName) {
  const cached = await caches.match(request);
  if (cached) return cached;

  try {
    const response = await fetch(request);
    if (response.ok) {
      const cache = await caches.open(cacheName);
      await cache.put(request, response.clone());
      const keys = await cache.keys();
      for (const key of keys.slice(0, Math.max(0, keys.length - 200))) await cache.delete(key);
    }
    return response;
  } catch (_) {
    return new Response('Not found', { status: 404 });
  }
}
