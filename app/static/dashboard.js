/* Сводка обновляется сама: раз в минуту страница берёт свежие числа с
   сервера и подменяет содержимое, не прыгая наверх. Скрытая вкладка сервер
   не беспокоит, а при возвращении на неё числа обновляются сразу. */
(function () {
  "use strict";
  var EVERY = 60000;
  var main = document.querySelector("main");
  var last = Date.now();
  var busy = false;
  if (!main || !window.fetch || !window.DOMParser) return;

  function refresh() {
    if (busy || document.hidden || Date.now() - last < EVERY - 1000) return;
    busy = true;
    last = Date.now();
    fetch("/admin/dashboard", { cache: "no-store", credentials: "same-origin" })
      .then(function (answer) {
        // Вход в админку закончился: вместо чисел пришла страница входа.
        if (answer.redirected) { location.reload(); return ""; }
        return answer.ok ? answer.text() : "";
      })
      .then(function (html) {
        var fresh = html && new DOMParser()
          .parseFromString(html, "text/html").querySelector("main");
        if (fresh && fresh.querySelector(".sum-head")) {
          main.innerHTML = fresh.innerHTML;
        }
      })
      // Нет связи - на экране остаются прежние числа и их время.
      .catch(function () {})
      .then(function () { busy = false; });
  }

  setInterval(refresh, EVERY);
  document.addEventListener("visibilitychange", refresh);
})();
