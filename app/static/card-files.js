/* Страница /files/<код>: следующее поле для документа и надпись
 * «Отправляем...» на кнопке. Без скрипта форма работает, только документ
 * за раз один. Подключается после photo-shrink.js: пока фото уменьшается,
 * он останавливает отправку, и кнопка тогда остаётся прежней.
 */
(function () {
  "use strict";
  var form = document.querySelector("form.files-form");
  if (!form) { return; }

  var more = form.querySelector(".docs-more");
  if (more) {
    var inputs = Array.prototype.slice.call(form.querySelectorAll(".docs-inputs input"));
    var refresh = function () {
      var shown = inputs.filter(function (input) { return !input.hidden; });
      var last = shown[shown.length - 1];
      more.hidden = !(last.files.length && shown.length < inputs.length);
    };
    inputs.forEach(function (input) { input.addEventListener("change", refresh); });
    more.addEventListener("click", function () {
      var next = inputs.filter(function (input) { return input.hidden; })[0];
      if (next) { next.hidden = false; next.click(); }
      refresh();
    });
  }

  var send = form.querySelector(".files-send");
  var label = send.textContent;
  form.addEventListener("submit", function (event) {
    if (event.defaultPrevented) { return; }
    send.textContent = send.dataset.busy;
    send.disabled = true;
  });
  // Вернулись кнопкой «Назад» - страница могла сохраниться с занятой кнопкой.
  window.addEventListener("pageshow", function () {
    send.textContent = label;
    send.disabled = false;
  });
})();
