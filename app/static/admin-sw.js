/* Работает только на ярлыке админки: принимает уведомление о новой заявке
   или отзыве и ставит число в красный кружок. Страницы сайта не перехватывает
   и ничего не хранит. Отдаётся маршрутом /admin/push/sw.js. */

self.addEventListener("install", function () { self.skipWaiting(); });
self.addEventListener("activate", function (event) {
  event.waitUntil(self.clients.claim());
});

self.addEventListener("push", function (event) {
  var data = {};
  try { data = event.data.json(); } catch (e) { /* покажем общий текст */ }

  var badge = Promise.resolve();
  if (typeof data.count === "number" && self.navigator.setAppBadge) {
    badge = (data.count
      ? self.navigator.setAppBadge(data.count)
      : self.navigator.clearAppBadge()).catch(function () {});
  }
  // Уведомление показываем всегда: за «немые» Safari отзывает разрешение.
  event.waitUntil(Promise.all([
    self.registration.showNotification(data.title || "Erekshe", {
      body: data.body || "Откройте админку.",
      icon: "/static/favicon/icon-192.png",
      tag: "moderation",
      renotify: true
    }),
    badge
  ]));
});

self.addEventListener("notificationclick", function (event) {
  event.notification.close();
  event.waitUntil(
    self.clients.matchAll({ type: "window" }).then(function (windows) {
      var open = windows[0];
      if (!open) return self.clients.openWindow("/admin#moderation");
      return open.focus().then(function (page) {
        return page.navigate("/admin#moderation");
      });
    })
  );
});
