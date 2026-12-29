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

  // Человек набирает свои даты: подмена страницы стёрла бы набранное.
  function choosing() {
    return [].some.call(main.querySelectorAll('input[type="date"]'), function (field) {
      return field === document.activeElement || field.value !== field.defaultValue;
    });
  }

  function refresh() {
    if (busy || choosing() || document.hidden || Date.now() - last < EVERY - 1000) return;
    busy = true;
    last = Date.now();
    // Адрес целиком: в нём выбранный срок.
    fetch(location.pathname + location.search, { cache: "no-store", credentials: "same-origin" })
      .then(function (answer) {
        // Вход в админку закончился: вместо чисел пришла страница входа.
        if (answer.redirected) { location.reload(); return ""; }
        return answer.ok ? answer.text() : "";
      })
      .then(function (html) {
        var fresh = html && new DOMParser()
          .parseFromString(html, "text/html").querySelector("main");
        if (fresh && fresh.querySelector(".sum-head") && !choosing()) {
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
