// Keeps only the empty app shell, so it opens without a connection. Never stores story text.
const NAME='rewind-15',SHELL=['/','/app.js','/style.css','/manifest.json','/icon.svg'];
self.addEventListener('install',e=>{self.skipWaiting();e.waitUntil(caches.open(NAME).then(c=>c.addAll(SHELL)))});
self.addEventListener('activate',e=>e.waitUntil(caches.keys().then(k=>Promise.all(k.filter(x=>x!==NAME).map(x=>caches.delete(x)))).then(()=>clients.claim())));
self.addEventListener('fetch',e=>{const p=new URL(e.request.url).pathname;if(e.request.method!=='GET'||!SHELL.includes(p))return;
 e.respondWith(fetch(e.request).then(r=>{if(r.ok){const c=r.clone();e.waitUntil(caches.open(NAME).then(x=>x.put(p,c)))}return r}).catch(()=>caches.match(p)))});
