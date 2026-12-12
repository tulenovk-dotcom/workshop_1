/* Анкета: выбор между бесплатным размещением и продвижением.
 *
 * Блок спрятан, пока не выбран город. С 16.11.2026 продвижение есть во
 * всех городах, в том числе вписанных через «Другой город».
 *
 * Без скрипта блок так и остаётся спрятанным, и человек размещается
 * бесплатно. Это намеренно: лучше не предложить платное, чем предложить
 * тому, кому оно не положено. Сервер в любом случае проверяет город заново.
 */
(function () {
  "use strict";

  var picker = document.querySelector("[data-plan-picker]");
  var choice = document.getElementById("city_choice");
  var other = document.getElementById("city_other");
  if (!picker || !choice) { return; }

  var otherCode = picker.dataset.cityOther || "other";
  // Сам ли человек выбрал вариант. Пока нет - при открытии блока
  // отмечаем продвижение. Выбрал «Бесплатно» - больше не трогаем.
  var chosen = picker.hasAttribute("data-plan-chosen");
  Array.prototype.forEach.call(
    picker.querySelectorAll('input[name="plan"]'),
    function (input) {
      input.addEventListener("change", function () { chosen = true; });
    }
  );

  function cityValue() {
    // «Другой город» вписывается в отдельное поле - оно и главнее.
    if (other && other.value.trim()) { return other.value.trim(); }
    return choice.value.trim();
  }

  function update() {
    var city = cityValue();
    var allowed = city !== "" && city !== otherCode;
    picker.hidden = !allowed;
    if (allowed && !chosen) {
      var paidDefault = picker.querySelector('input[value="promo"]');
      if (paidDefault) { paidDefault.checked = true; }
    }
    if (!allowed) {
      // Спрятали - значит выбор снят: иначе человек сменил город, а
      // отметка о продвижении осталась бы висеть незаметно для него.
      var free = picker.querySelector('input[value="free"]');
      if (free) { free.checked = true; }
    }
  }

  // Нажали на срок - значит выбрали платное. Иначе человек ткнёт в
  // «6 месяцев», а отправится бесплатное размещение, и он об этом
  // не узнает.
  var terms = picker.querySelectorAll('input[name="promo_term"]');
  Array.prototype.forEach.call(terms, function (term) {
    term.addEventListener("change", function () {
      var paid = picker.querySelector('input[value="promo"]');
      if (paid) { paid.checked = true; }
    });
  });

  choice.addEventListener("change", update);
  if (other) { other.addEventListener("input", update); }
  update();
})();
