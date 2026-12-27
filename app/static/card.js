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

/* Фото или логотип растёт на своём месте.
 *
 * Нажатие увеличивает снимок почти до ширины карточки, второе нажатие,
 * нажатие мимо или Escape возвращают прежний размер. Пропорции берём у
 * самого снимка: в маленьком квадрате края срезаны, в большом виде он
 * показан целиком. Очень длинный снимок умещается в высоту экрана.
 * Оригинал загружается только при первом увеличении.
 */
(function () {
  "use strict";

  var button = document.getElementById("photo-zoom");
  var image = button && button.querySelector("img");
  if (!image) { return; }

  var MAX_WIDTH = 440;
  var small = image.getAttribute("src");
  var full = button.getAttribute("data-full");
  var timer = 0;

  function isOpen() { return button.getAttribute("aria-expanded") === "true"; }

  function grow() {
    if (!image.naturalWidth) { return; }
    var ratio = image.naturalHeight / image.naturalWidth;
    var room = button.parentElement.getBoundingClientRect().right
      - button.getBoundingClientRect().left;
    var width = Math.min(room, MAX_WIDTH);
    var tallest = Math.max(window.innerHeight - 120, 200);
    if (width * ratio > tallest) { width = tallest / ratio; }
    image.style.width = Math.round(width) + "px";
    image.style.height = Math.round(width * ratio) + "px";
  }

  function open() {
    if (!image.naturalWidth) { return; }
    clearTimeout(timer);
    button.classList.add("is-raised");
    button.setAttribute("aria-expanded", "true");
    grow();
    if (full && full !== small) {
      // Подменяем, когда оригинал уже загружен: иначе снимок мигнул бы.
      var original = new Image();
      original.onload = function () { image.src = original.src; };
      original.src = full;
      full = "";
    }
    timer = setTimeout(function () {
      if (isOpen()) { image.scrollIntoView({ block: "nearest", behavior: "smooth" }); }
    }, 280);
  }

  function close() {
    if (!isOpen()) { return; }
    clearTimeout(timer);
    button.setAttribute("aria-expanded", "false");
    image.style.width = "";
    image.style.height = "";
    // Поверх текста держим, пока снимок не сожмётся.
    timer = setTimeout(function () { button.classList.remove("is-raised"); }, 260);
  }

  button.addEventListener("click", function () {
    if (isOpen()) { close(); } else { open(); }
  });
  document.addEventListener("click", function (event) {
    if (!button.contains(event.target)) { close(); }
  });
  document.addEventListener("keydown", function (event) {
    if (event.key === "Escape") { close(); }
  });
  window.addEventListener("resize", function () { if (isOpen()) { grow(); } }, { passive: true });
})();
