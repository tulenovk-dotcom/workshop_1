/* Списки в шапке телефона: язык и меню.
 *
 * Открываются они сами, это обычные <details>. Скрипт только закрывает
 * открытый список: когда нажали мимо него, открыли соседний или нажали Esc.
 * Без скрипта всё работает, но закрывать список надо той же кнопкой.
 */
(function () {
  "use strict";

  var drops = Array.prototype.slice.call(document.querySelectorAll(".header-drop"));

  document.addEventListener("click", function (event) {
    drops.forEach(function (drop) {
      if (drop.open && !drop.contains(event.target)) {
        drop.open = false;
      }
    });
  });

  document.addEventListener("keydown", function (event) {
    if (event.key !== "Escape") {
      return;
    }
    drops.forEach(function (drop) {
      if (drop.open) {
        drop.open = false;
        drop.querySelector("summary").focus();
      }
    });
  });
})();
