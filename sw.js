/* Permet d'installer la page sur un téléphone. Seule la coquille (page, icônes, réseau RTE) est gardée hors connexion :
   les points chauds, prévisions et vent viennent TOUJOURS du réseau, pour ne jamais présenter de vieilles données comme actuelles. */
const V='feux-rte-2',COQUILLE=['./','index.html','manifest.webmanifest','icones/icone-192.png','data/rte_lines_sw.json','data/rte_sites_sw.json','data/rte_cables_sw.json','config/departements.json','data/departements_france.geojson'];
self.addEventListener('install',e=>{e.waitUntil(caches.open(V).then(c=>c.addAll(COQUILLE)).then(()=>self.skipWaiting()));});
self.addEventListener('activate',e=>{e.waitUntil(caches.keys().then(k=>Promise.all(k.filter(x=>x!==V).map(x=>caches.delete(x)))).then(()=>self.clients.claim()));});
self.addEventListener('fetch',e=>{const u=new URL(e.request.url);
  if(e.request.method!=='GET'||u.origin!==location.origin)return;                       // tout le reste (robot, cartes, météo) : réseau direct
  const cle=u.origin+u.pathname;
  e.respondWith(fetch(e.request).then(r=>{if(r.ok&&COQUILLE.some(f=>new URL(f,self.registration.scope).href===cle)){const c=r.clone();e.waitUntil(caches.open(V).then(x=>x.put(cle,c)));}return r;})
    .catch(()=>caches.match(cle).then(r=>r||Response.error())));});
