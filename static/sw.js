/* CALM Service Worker — network-first for API, cache-first for static assets */
var CACHE_NAME = 'calm-v2';
var SHELL_ASSETS = [
  '/',
  '/tornado',
  '/static/js/tornado_location_search.js'
];

self.addEventListener('install', function(e) {
  e.waitUntil(
    caches.open(CACHE_NAME).then(function(cache) {
      return cache.addAll(SHELL_ASSETS).catch(function() {});
    })
  );
  self.skipWaiting();
});

self.addEventListener('activate', function(e) {
  e.waitUntil(
    caches.keys().then(function(keys) {
      return Promise.all(
        keys.filter(function(k) { return k !== CACHE_NAME; })
            .map(function(k) { return caches.delete(k); })
      );
    })
  );
  self.clients.claim();
});

self.addEventListener('fetch', function(e) {
  var url = new URL(e.request.url);

  // Network-first for API calls — always want fresh data
  if (url.pathname.startsWith('/api/')) {
    e.respondWith(
      fetch(e.request).catch(function() {
        return new Response(JSON.stringify({error: 'offline'}), {
          headers: {'Content-Type': 'application/json'}
        });
      })
    );
    return;
  }

  // Cache-first for static assets
  if (url.pathname.startsWith('/static/')) {
    e.respondWith(
      caches.match(e.request).then(function(cached) {
        if (cached) return cached;
        return fetch(e.request).then(function(resp) {
          var clone = resp.clone();
          caches.open(CACHE_NAME).then(function(c) { c.put(e.request, clone); });
          return resp;
        });
      })
    );
    return;
  }

  // Network-first for HTML pages
  e.respondWith(
    fetch(e.request).catch(function() {
      return caches.match(e.request);
    })
  );
});

// ── Push notifications ────────────────────────────────────────────────────────
self.addEventListener('push', function(event) {
  var data = {};
  if (event.data) {
    try { data = event.data.json(); } catch (e) { data = { title: 'CALM Alert', body: event.data.text() }; }
  }
  var options = {
    body:     data.body   || 'New tornado prediction',
    icon:     data.icon   || '/preview/logo',
    badge:    data.badge  || '/preview/favicon',
    data:     data.data   || { url: '/preview' },
    vibrate:  [200, 100, 200, 100, 200],
    tag:      data.tag    || 'calm-prediction',
    renotify: true,
    requireInteraction: true,
  };
  event.waitUntil(
    self.registration.showNotification(data.title || 'CALM Tornado Alert', options)
  );
});

self.addEventListener('notificationclick', function(event) {
  event.notification.close();
  var url = (event.notification.data && event.notification.data.url) || '/preview';
  event.waitUntil(
    clients.matchAll({ type: 'window', includeUncontrolled: true }).then(function(wcs) {
      for (var i = 0; i < wcs.length; i++) {
        if (wcs[i].url.indexOf('/preview') !== -1 && 'focus' in wcs[i]) {
          if ('navigate' in wcs[i]) {
            return wcs[i].navigate(url).then(function(client) {
              return client ? client.focus() : wcs[i].focus();
            }).catch(function() {
              return wcs[i].focus();
            });
          }
          return wcs[i].focus();
        }
      }
      if (clients.openWindow) return clients.openWindow(url);
    })
  );
});
