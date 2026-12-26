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

/* Кнопки связи внизу экрана телефона.
 *
 * Появляются, когда верхние кнопки ушли вверх из вида, и прячутся, когда те
 * снова видны: две одинаковые пары на экране не нужны. Пока человек пишет
 * отзыв, панели нет - вместе с клавиатурой она закрыла бы поле.
 * На компьютере панель скрыта стилями.
 */
(function () {
  "use strict";

  var bar = document.getElementById("contact-bar");
  var actions = document.getElementById("contact-actions");
  if (!bar || !actions || !("IntersectionObserver" in window)) { return; }

  var passed = false;
  var typing = false;

  function update() {
    bar.hidden = !passed || typing;
    document.documentElement.classList.toggle("has-contact-bar", !bar.hidden);
  }

  new IntersectionObserver(function (entries) {
    var entry = entries[entries.length - 1];
    passed = !entry.isIntersecting && entry.boundingClientRect.bottom <= 0;
    update();
  }).observe(actions);

  var form = document.querySelector(".review-form");
  if (form) {
    form.addEventListener("focusin", function (event) {
      typing = event.target.matches("input:not([type=checkbox]), textarea, select");
      update();
    });
    form.addEventListener("focusout", function () { typing = false; update(); });
  }
})();
