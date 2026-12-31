// Offline cache for the hosted web build.
// - the page itself (index.html, navigations): network first, so an update shows on the next load; the cached copy is the offline fallback
// - the app's other files (manifest, icon, licence texts): cache first
// - never touched: paths under /api/ (the desktop bridge's live stream and jobs), requests that are not GET, other origins.
//   Map tiles are therefore never cached (privacy + OSM policy); nothing but the four files below and the page is ever stored.
// The page does not register this worker on localhost, where the bridge serves the app; one left there by an older build removes itself.
const CACHE='unidentified-v6',ASSETS=['./index.html','./manifest.webmanifest','./icon-512.png','./licences.txt'];
const LOCAL=/^(localhost|127\.0\.0\.1|\[::1\])$/.test(location.hostname),ROOT=new URL('./',location).pathname,INDEX=new URL('./index.html',location).href;
self.addEventListener('install',e=>{e.waitUntil((LOCAL?Promise.resolve():caches.open(CACHE).then(c=>c.addAll(ASSETS))).then(()=>self.skipWaiting()));});
self.addEventListener('activate',e=>{e.waitUntil(caches.keys().then(ks=>Promise.all(ks.filter(k=>k.startsWith('unidentified-')&&(LOCAL||k!==CACHE)).map(k=>caches.delete(k)))).then(()=>LOCAL?self.registration.unregister():self.clients.claim()));});
self.addEventListener('fetch',e=>{const q=e.request,u=new URL(q.url);
  if(LOCAL||q.method!=='GET'||u.origin!==location.origin||u.pathname.startsWith('/api/'))return;
  const page=u.pathname===ROOT||u.pathname===ROOT+'index.html';
  if(page||q.mode==='navigate')e.respondWith(fetch(q).then(r=>{if(page&&r.ok&&r.type==='basic'&&!r.redirected){const copy=r.clone();e.waitUntil(caches.open(CACHE).then(c=>c.put(INDEX,copy)));}return r;}).catch(()=>caches.match(page?INDEX:q).then(r=>r||Response.error())));
  else e.respondWith(caches.match(q).then(r=>r||fetch(q)));});
