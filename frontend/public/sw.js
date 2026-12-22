/* Tablyx service worker: keeps a copy of the app on the device so the POS opens without internet (offline cash
 * mode, quick service part 3). It never stores API responses: sales made offline are kept by the app itself
 * (IndexedDB) and uploaded when the connection is back.
 *
 * - Pages: network first; with no network, the cached app (index.html) is served.
 * - Built files with a content hash in their name never change: cache first.
 * - Anything else from this site (dev builds, icons, fonts): network first, cache as a fallback.
 * The page can also ask for files it has already loaded to be stored ({type: 'cache', urls: [...]}). */
const CACHE = 'tablyx-app-v1';
const MAX_ENTRIES = 400;
const HASHED = /-[A-Z0-9]{8}\.(js|css|woff2?|ttf|svg|png)$/i;

self.addEventListener('install', (e) => {
  e.waitUntil(caches.open(CACHE).then((c) => c.addAll(['/index.html', '/manifest.webmanifest'])).catch(() => undefined));
  self.skipWaiting();
});

self.addEventListener('activate', (e) => {
  e.waitUntil((async () => {
    for (const k of await caches.keys()) if (k !== CACHE) await caches.delete(k);
    await self.clients.claim();
  })());
});

function cacheable(req) {
  if (req.method !== 'GET') return false;
  const url = new URL(req.url);
  return url.origin === self.location.origin && !url.pathname.startsWith('/api/');
}

async function put(req, res) {
  if (!res || res.status !== 200 || res.type !== 'basic') return;
  const c = await caches.open(CACHE);
  await c.put(req, res);
  const keys = await c.keys();
  for (const k of keys.slice(0, Math.max(0, keys.length - MAX_ENTRIES))) await c.delete(k);
}

async function networkFirst(req, fallback) {
  try {
    const res = await fetch(req);
    put(fallback ?? req, res.clone());
    return res;
  } catch (err) {
    const hit = await caches.match(fallback ?? req, { ignoreVary: true, ignoreSearch: req.mode === 'navigate' });
    if (hit) return hit;
    throw err;
  }
}

async function cacheFirst(req) {
  const hit = await caches.match(req, { ignoreVary: true });
  if (hit) return hit;
  const res = await fetch(req);
  put(req, res.clone());
  return res;
}

self.addEventListener('fetch', (e) => {
  const req = e.request;
  if (!cacheable(req)) return;
  if (req.mode === 'navigate') { e.respondWith(networkFirst(req, '/index.html')); return; }
  const path = new URL(req.url).pathname;
  e.respondWith(HASHED.test(path) ? cacheFirst(req) : networkFirst(req));
});

self.addEventListener('message', (e) => {
  if (e.data?.type !== 'cache' || !Array.isArray(e.data.urls)) return;
  e.waitUntil((async () => {
    const c = await caches.open(CACHE);
    for (const u of e.data.urls.slice(0, 300)) {
      const req = new Request(u, { credentials: 'same-origin' });
      if (!cacheable(req) || await c.match(req, { ignoreVary: true })) continue;
      try { put(req, await fetch(req)); } catch { /* try again next time */ }
    }
  })());
});
