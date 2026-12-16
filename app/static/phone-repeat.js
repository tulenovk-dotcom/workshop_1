/* Анкета: предупреждение, что номер уже есть в каталоге.
 *
 * Человек ввёл телефон или WhatsApp - сайт спрашивает сервер, нет ли
 * карточки с таким номером. Есть - под полями появляется ссылка на неё и
 * галочка «всё равно отправить». Пока галочка не стоит, браузер не даёт
 * отправить форму: так выбранные файлы не теряются.
 *
 * Без скрипта то же самое проверяет сервер при отправке.
 */
(function () {
  "use strict";

  var box = document.querySelector("[data-phone-repeat]");
  var fields = [document.getElementById("phone"), document.getElementById("whatsapp")];
  if (!box || !fields[0] || !window.fetch) { return; }

  var list = box.querySelector("[data-phone-repeat-list]");
  var agree = box.querySelector('input[name="repeat_ok"]');
  var asked = null;
  var timer = null;

  // Десять цифр без кода страны, как на сервере. Неполный номер - пусто.
  function digits(field) {
    var found = field ? field.value.replace(/\D/g, "") : "";
    if (found.length === 11 && (found[0] === "7" || found[0] === "8")) {
      found = found.slice(1);
    }
    return found.length === 10 ? found : "";
  }

  function show(cards) {
    list.textContent = "";
    cards.forEach(function (card) {
      var item = document.createElement("li");
      var link = document.createElement("a");
      link.href = card.url;
      link.target = "_blank";
      link.rel = "noopener";
      link.textContent = card.name;
      item.appendChild(link);
      item.appendChild(document.createTextNode(", " + card.city));
      list.appendChild(item);
    });
    box.hidden = cards.length === 0;
    agree.required = cards.length > 0;
    agree.checked = false;
  }

  function check() {
    var key = fields.map(digits).join("|");
    if (key === asked) { return; }
    asked = key;
    if (key === "|") { show([]); return; }
    var body = new FormData();
    body.append("phone", digits(fields[0]));
    body.append("whatsapp", digits(fields[1]));
    fetch(box.dataset.url, {
      method: "POST",
      body: body,
      headers: { "Accept": "application/json" },
      credentials: "same-origin"
    }).then(function (response) {
      if (!response.ok) { throw new Error("status"); }
      return response.json();
    }).then(function (data) {
      // Пока шёл ответ, номер могли поправить: старый ответ не нужен.
      if (key === asked) { show(data.cards); }
    }).catch(function () {
      // Не получилось спросить - не мешаем, сервер проверит при отправке.
      if (key === asked) { asked = null; show([]); }
    });
  }

  fields.forEach(function (field) {
    if (!field) { return; }
    field.addEventListener("input", function () {
      clearTimeout(timer);
      timer = setTimeout(check, 400);
    });
    field.addEventListener("change", check);
  });

  if (box.hidden) { check(); } else { asked = fields.map(digits).join("|"); }
})();
