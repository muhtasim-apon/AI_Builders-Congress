/* Kaktarua service worker: Web Push only (DECISIONS D-057).
 * Deliberately has NO fetch handler and caches nothing, so it can never serve stale or another
 * user's data. It shows the alert text the server sent (fixed bn/en template, no personal data)
 * and opens the in-app alerts page; the link is forced to a same-origin path. */
self.addEventListener('install', () => self.skipWaiting())
self.addEventListener('activate', (event) => event.waitUntil(self.clients.claim()))

self.addEventListener('push', (event) => {
  let data = {}
  try {
    data = event.data ? event.data.json() : {}
  } catch {
    data = {}
  }
  const title = typeof data.title === 'string' ? data.title.slice(0, 60) : 'কাকতাড়ুয়া'
  const body = typeof data.body === 'string' ? data.body.slice(0, 300) : ''
  event.waitUntil(
    self.registration.showNotification(title, {
      body,
      icon: '/favicon.svg',
      tag: 'cg-alert',
      lang: 'bn',
      data: { link: '/app/alerts' },
    }),
  )
})

self.addEventListener('notificationclick', (event) => {
  event.notification.close()
  const target = new URL('/app/alerts', self.location.origin).href
  event.waitUntil(
    self.clients.matchAll({ type: 'window', includeUncontrolled: true }).then((wins) => {
      for (const w of wins) {
        if (new URL(w.url).origin === self.location.origin && 'focus' in w) {
          return w.navigate(target).then((c) => (c || w).focus())
        }
      }
      return self.clients.openWindow(target)
    }),
  )
})
