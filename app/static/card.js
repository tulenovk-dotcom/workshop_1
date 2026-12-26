/* Длинное описание в карточке места занятий.
 *
 * На телефоне описание свёрнуто стилями до нескольких строк, чтобы адрес
 * и методы были ближе. Кнопка «Читать полностью» его раскрывает. Если
 * текст и так поместился, кнопка не нужна и не показывается.
 *
 * Без скриптов описание показывается целиком: об этом заботится блок
 * noscript рядом с ним.
 */
(function () {
  "use strict";

  var text = document.getElementById("provider-description");
  var button = document.getElementById("description-more");
  if (!text || !button) { return; }

  function check() {
    if (!text.classList.contains("is-clamped")) { return; }
    button.hidden = text.scrollHeight <= text.clientHeight + 2;
  }

  button.addEventListener("click", function () {
    text.classList.remove("is-clamped");
    button.hidden = true;
    // Кнопка исчезла - клавиатуру переводим на раскрытый текст.
    text.setAttribute("tabindex", "-1");
    text.focus({ preventScroll: true });
  });

  window.addEventListener("resize", check, { passive: true });
  // Шрифт догружается позже разметки и меняет число строк.
  if (document.fonts && document.fonts.ready) { document.fonts.ready.then(check); }
  check();
})();
