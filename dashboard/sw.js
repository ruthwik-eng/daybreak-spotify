// Cache only the public offline screen. Never cache account, command or player data.
self.addEventListener("install",event=>{
  event.waitUntil(caches.open("daybreak-offline-1").then(cache=>cache.add("./offline.html")));
});
self.addEventListener("fetch",event=>{
  if(event.request.mode==="navigate")
    event.respondWith(fetch(event.request).catch(()=>caches.match("./offline.html")));
});
self.addEventListener("push",event=>{
  if(!event.data)return;
  const message=event.data.json().notification;
  if(message)event.waitUntil(self.registration.showNotification("Devotional alarm",{
    body:message.body,icon:"./icon-192.png",tag:"daybreak-alarm"
  }));
});
self.addEventListener("notificationclick",event=>{
  event.notification.close();
  event.waitUntil(clients.openWindow("./"));
});
