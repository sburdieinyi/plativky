/* Платівки, offline. Pages and data: fresh from the network when there is one, the kept copy otherwise.
   Covers and sound never change under the same name, so the kept copy always wins. */
const CACHE = "plativky-1", loading = new Map();
self.addEventListener("install", () => self.skipWaiting());
self.addEventListener("activate", e => e.waitUntil(
  caches.keys().then(ks => Promise.all(ks.filter(k => k.startsWith("plativky-") && k !== CACHE).map(k => caches.delete(k)))).then(() => self.clients.claim())));

self.addEventListener("fetch", e => {
  const u = new URL(e.request.url);
  if (e.request.method !== "GET" || u.origin !== location.origin) return;
  e.respondWith(answer(e.request, u));
});

async function answer(req, u) {
  const cache = await caches.open(CACHE), key = u.origin + u.pathname;
  if (/\/(art|audio)\//.test(u.pathname)) {
    let res = await cache.match(key);
    if (!res) {                                   // Safari asks for one sound several times at once: one download serves them all
      if (!loading.has(key)) loading.set(key, fetch(key).then(async r => { if (r.status === 200) await cache.put(key, r.clone()); return r; }).finally(() => loading.delete(key)));
      res = (await loading.get(key)).clone();
    }
    return ranged(req, res);
  }
  try {
    const res = await fetch(key, { cache: "no-cache" });
    if (res.status === 200) cache.put(key, res.clone());
    return res;
  } catch (err) {
    const kept = await cache.match(key);
    if (kept) return kept;
    throw err;
  }
}

/* Safari asks for sound in byte ranges and will not play a plain 200 */
async function ranged(req, res) {
  const h = req.headers.get("range"), m = h && /bytes=(\d*)-(\d*)/.exec(h);
  if (!m || res.status !== 200) return res;
  const buf = await res.arrayBuffer(), size = buf.byteLength;
  let a = m[1] === "" ? Math.max(0, size - Number(m[2])) : Number(m[1]);
  let b = m[1] === "" || m[2] === "" ? size - 1 : Math.min(Number(m[2]), size - 1);
  if (a >= size || a > b) return new Response(null, { status: 416, headers: { "Content-Range": `bytes */${size}` } });
  return new Response(buf.slice(a, b + 1), { status: 206, headers: {
    "Content-Type": res.headers.get("Content-Type") || "audio/mpeg", "Content-Length": String(b - a + 1),
    "Content-Range": `bytes ${a}-${b}/${size}`, "Accept-Ranges": "bytes" } });
}
