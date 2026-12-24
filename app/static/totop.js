/* Кнопка «наверх».
 *
 * Зачем: каталог, список методов и таблицы в админке длинные, и листать
 * обратно к началу руками долго. Кнопка появляется внизу по центру и
 * возвращает к началу страницы одним нажатием.
 *
 * Появляется, только когда человек листает вверх и до начала ещё больше
 * экрана с половиной. Пока он читает и листает вниз, кнопки нет: она
 * ложилась бы на текст карточек.
 *
 * Разметка приходит с атрибутом hidden, и снимает его этот скрипт. Если
 * скрипт не выполнится, кнопки просто не будет: страница листается как
 * обычно, и ничего не ломается.
 */
(function () {
  "use strict";

  var button = document.getElementById("to-top");
  if (!button) {
    return;
  }

  var shown = false;
  var waiting = false;
  var last = window.pageYOffset || 0;
  // Мелкое дрожание пальца за смену направления не считаем.
  var STEP = 12;

  function update() {
    waiting = false;
    var offset = window.pageYOffset || document.documentElement.scrollTop || 0;
    // Упругая прокрутка на айфоне у нижнего края отскакивает вверх сама.
    var end = document.documentElement.scrollHeight - window.innerHeight;
    offset = Math.min(offset, end);
    var need = shown;
    if (offset <= window.innerHeight * 1.5) {
      need = false;
      last = offset;
    } else if (Math.abs(offset - last) >= STEP) {
      need = offset < last;
      last = offset;
    }
    if (need === shown) {
      return;
    }
    shown = need;
    button.classList.toggle("is-visible", need);
  }

  // Прокрутка сыплет событиями пачками; считаем не чаще, чем рисует браузер.
  function onScroll() {
    if (waiting) {
      return;
    }
    waiting = true;
    if (window.requestAnimationFrame) {
      window.requestAnimationFrame(update);
    } else {
      update();
    }
  }

  function calmMotion() {
    return window.matchMedia &&
      window.matchMedia("(prefers-reduced-motion: reduce)").matches;
  }

  button.addEventListener("click", function () {
    if ("scrollBehavior" in document.documentElement.style) {
      window.scrollTo({ top: 0, behavior: calmMotion() ? "auto" : "smooth" });
    } else {
      window.scrollTo(0, 0);
    }

    // Клавиатуру тоже возвращаем в начало: иначе следующий Tab продолжил бы
    // ходить по ссылкам подвала, которых на экране уже нет. Прокрутку при
    // этом не трогаем, её делает scrollTo выше.
    var logo = document.querySelector(".site-header .logo");
    if (logo && typeof logo.focus === "function") {
      try {
        logo.focus({ preventScroll: true });
      } catch (error) {
        logo.focus();
      }
    }
  });

  button.hidden = false;
  window.addEventListener("scroll", onScroll, { passive: true });
  window.addEventListener("resize", onScroll, { passive: true });
  update();
})();
