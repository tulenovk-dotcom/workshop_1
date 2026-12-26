/* Число на ярлыке админки. Подключается только на страницах, открытых
   администратором, и на странице входа. Две задачи:
   1. подправить число в кружке, пока админка открыта: уведомления приходят
      только о новом, а проверенное убавляет число здесь;
   2. включить и выключить уведомления на этом устройстве (блок в /admin). */
(function () {
  var script = document.currentScript;
  var signedIn = script.hasAttribute("data-signed-in");

  function setBadge(count) {
    if (!navigator.setAppBadge) return;
    (count ? navigator.setAppBadge(count) : navigator.clearAppBadge())
      .catch(function () { /* уведомления не разрешены, кружка нет */ });
  }

  if (!signedIn) { setBadge(0); return; }
  setBadge(Number(script.getAttribute("data-count")) || 0);

  function refresh() {
    fetch("/admin/push/count", { cache: "no-store" })
      .then(function (r) { return r.ok ? r.json() : null; })
      .then(function (data) { if (data) setBadge(data.count); })
      .catch(function () { /* нет сети: число поправится в другой раз */ });
  }
  document.addEventListener("visibilitychange", function () {
    if (document.visibilityState === "visible") refresh();
  });
  document.addEventListener("click", function (event) {
    if (event.target.closest('a[href="/admin/logout"]')) setBadge(0);
  });

  var box = document.querySelector("[data-push]");
  if (!box) return;
  var key = box.getAttribute("data-push");
  var status = box.querySelector("[data-push-status]");
  var steps = box.querySelector("[data-push-steps]");
  var buttons = {};
  box.querySelectorAll("[data-push-do]").forEach(function (button) {
    buttons[button.getAttribute("data-push-do")] = button;
  });

  function show(text, names) {
    status.textContent = text;
    Object.keys(buttons).forEach(function (name) {
      buttons[name].hidden = names.indexOf(name) < 0;
      buttons[name].disabled = false;
    });
  }
  function showOn(text) {
    steps.hidden = true;
    show(text || "Уведомления на этом устройстве включены.", ["test", "off"]);
  }
  function showOff(text) {
    show(text || "Уведомления на этом устройстве выключены.", ["on"]);
  }

  var installed = window.matchMedia("(display-mode: standalone)").matches ||
    navigator.standalone === true;
  // iPad в обычном режиме называет себя Mac, выдаёт его сенсорный экран.
  var phone = /iPhone|iPad|iPod/.test(navigator.userAgent) ||
    (/Mac/.test(navigator.userAgent) && navigator.maxTouchPoints > 1);

  if (!installed) {
    // Кружок бывает только у ярлыка, а не у вкладки браузера.
    var name = phone ? "phone" : "computer";
    steps.hidden = false;
    steps.querySelector('[data-push-for="' + name + '"]').hidden = false;
    show("Сначала добавьте ярлык админки и откройте её с него.", []);
    return;
  }
  if (!("serviceWorker" in navigator) || !("PushManager" in window) ||
      !("Notification" in window)) {
    show("Это устройство не умеет показывать кружок. На iPhone нужна iOS 16.4 или новее.", []);
    return;
  }

  function keyBytes() {
    var raw = atob(key.replace(/-/g, "+").replace(/_/g, "/"));
    return Uint8Array.from(raw, function (c) { return c.charCodeAt(0); });
  }
  function sameKey(subscription) {
    var used = subscription.options && subscription.options.applicationServerKey;
    if (!used) return true;
    var a = new Uint8Array(used), b = keyBytes();
    return a.length === b.length && a.every(function (v, i) { return v === b[i]; });
  }
  function post(path, data) {
    return fetch(path, {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify(data || {})
    }).then(function (r) {
      if (!r.ok) throw new Error("server");
      return r.json();
    });
  }
  function subscribe(registration) {
    return registration.pushManager.subscribe({
      userVisibleOnly: true, applicationServerKey: keyBytes()
    }).then(save);
  }
  function save(subscription) {
    return post("/admin/push/on", subscription.toJSON());
  }
  function blocked() {
    show("Уведомления запрещены. Разрешите их в настройках устройства: " +
      "«Уведомления», затем «Erekshe админка».", []);
  }

  var ready = navigator.serviceWorker
    .register("/admin/push/sw.js", { scope: "/admin" })
    .then(function (registration) {
      if (registration.active) return registration;
      // Подписаться можно только через уже работающий файл.
      return new Promise(function (resolve) {
        var worker = registration.installing || registration.waiting;
        worker.addEventListener("statechange", function () {
          if (worker.state === "activated") resolve(registration);
        });
      });
    });

  ready.then(function (registration) {
    if (Notification.permission === "denied") return blocked();
    return registration.pushManager.getSubscription().then(function (subscription) {
      if (!subscription || Notification.permission !== "granted") return showOff();
      // Сервер мог забыть устройство (выход из админки, новая база на
      // тестовом сайте) - напоминаем о нём при каждом открытии.
      var again = sameKey(subscription) ? save(subscription)
        : subscription.unsubscribe().then(function () { return subscribe(registration); });
      return again.then(function () { showOn(); });
    });
  }).catch(function () {
    showOff("Уведомления не подключились. Включите их ещё раз.");
  });

  buttons.on.addEventListener("click", function () {
    buttons.on.disabled = true;
    // Разрешение спрашиваем прямо в нажатии: иначе Safari его не покажет.
    Notification.requestPermission().then(function (answer) {
      if (answer === "denied") return blocked();
      if (answer !== "granted") return showOff("Вы не разрешили уведомления.");
      return ready.then(subscribe).then(function () { showOn(); refresh(); });
    }).catch(function () {
      showOff("Не получилось включить. Проверьте интернет и нажмите ещё раз.");
    });
  });

  buttons.test.addEventListener("click", function () {
    buttons.test.disabled = true;
    post("/admin/push/test").then(function (data) {
      showOn(data.accepted ? "Уведомление отправлено, появится через несколько секунд."
        : "Уведомление не ушло. Выключите и включите уведомления заново.");
    }).catch(function () {
      showOn("Не получилось отправить. Проверьте интернет и нажмите ещё раз.");
    });
  });

  buttons.off.addEventListener("click", function () {
    buttons.off.disabled = true;
    ready.then(function (registration) {
      return registration.pushManager.getSubscription();
    }).then(function (subscription) {
      if (!subscription) return;
      return post("/admin/push/off", { endpoint: subscription.endpoint })
        .then(function () { return subscription.unsubscribe(); });
    }).then(function () { setBadge(0); showOff(); }).catch(function () {
      showOn("Не получилось выключить. Проверьте интернет и нажмите ещё раз.");
    });
  });
})();
