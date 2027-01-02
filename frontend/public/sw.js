/* CALM Service Worker — handles notification clicks for background push */
self.addEventListener('install', () => self.skipWaiting());
self.addEventListener('activate', (e) => e.waitUntil(self.clients.claim()));

self.addEventListener('notificationclick', (event) => {
  event.notification.close();
  const url = event.notification.data?.url ?? '/tornado';
  event.waitUntil(
    self.clients.matchAll({ type: 'window', includeUncontrolled: true }).then((clientList) => {
      for (const client of clientList) {
        if (client.url.includes('/tornado') && 'focus' in client) {
          return client.focus();
        }
      }
      return self.clients.openWindow(url);
    })
  );
});

/* Background push events (future VAPID support) */
self.addEventListener('push', (event) => {
  if (!event.data) return;
  const payload = event.data.json();
  event.waitUntil(
    self.registration.showNotification(payload.title ?? 'CALM Alert', {
      body: payload.body ?? '',
      icon: '/favicon.ico',
      badge: '/favicon.ico',
      tag: payload.tag ?? 'calm-alert',
      data: { url: payload.url ?? '/tornado' },
      requireInteraction: payload.requireInteraction ?? false,
    })
  );
});
