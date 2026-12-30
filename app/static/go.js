/* Кнопка WhatsApp: ключ подставляется в ссылку в момент нажатия.
 *
 * Сама ссылка в странице номера не даёт: так его не соберёт программа,
 * которая ходит по ссылкам подряд. Человек нажимает - скрипт добавляет ключ,
 * и дальше всё идёт обычным переходом: та же вкладка, то же приложение.
 *
 * Без скрипта ссылка ведёт на карточку с кнопкой подтверждения.
 */
(function () {
  "use strict";

  function addKey(event) {
    // Нажатие, которое сделал не человек, а другой скрипт.
    if (event.isTrusted === false) { return; }
    var node = event.target;
    var link = node && node.closest ? node.closest("a[data-go-key]") : null;
    if (!link) { return; }
    var key = link.getAttribute("data-go-key");
    link.removeAttribute("data-go-key");
    link.href += (link.href.indexOf("?") === -1 ? "?" : "&") + "k=" + encodeURIComponent(key);
  }

  // Одного click мало: «открыть в новой вкладке» и долгое нажатие идут мимо.
  ["pointerdown", "touchstart", "mousedown", "keydown", "contextmenu", "click", "auxclick"]
    .forEach(function (name) {
      document.addEventListener(name, addKey, { capture: true, passive: true });
    });
})();
