/* Анкета и страница /files/<код>: большое фото становится легче прямо в браузере.
 *
 * Снимок с телефона весит 5-10 МБ, а фото для карточки сервер принимает
 * до 2 МБ. Заявку целиком больше 45 МБ веб-сервер отклоняет раньше, чем
 * запрос дойдёт до приложения: человек видит голую страницу с ошибкой,
 * а заявка пропадает.
 *
 * Поэтому фото уменьшаем сразу после выбора и подставляем в то же поле.
 * PDF и GIF уменьшить нельзя: слишком большой файл убираем из поля и
 * говорим, что с ним делать. Заявка уходит в любом случае.
 *
 * Тексты приходят из шаблона в data-атрибутах: так их видит перевод.
 * Пределы подобраны под client_max_body_size в deploy/nginx-erekshe.conf.
 */
(function () {
  "use strict";

  var MB = 1024 * 1024;
  var SOURCE_MAX = 20 * MB;       // больше не берёмся: телефону не хватит памяти
  var TOTAL_MAX = 43 * MB;        // все файлы заявки вместе
  var RULES = {
    logo: { side: 1600, target: 0.7 * MB, plainMax: 2 * MB },
    documents: { side: 2200, target: 0.6 * MB, plainMax: 8 * MB }
  };

  var form = document.querySelector("form.application-form, form.files-form");
  if (!form) { return; }
  var inputs = Array.prototype.slice.call(form.querySelectorAll('input[type="file"]'));
  var pending = 0;
  var sendWhenReady = false;

  function fileOf(input) { return input.files && input.files[0]; }

  function say(input, key, warn) {
    var line = input.closest(".field").querySelector("[data-file-status]");
    if (!line) { return; }
    line.textContent = key ? line.dataset[key] || "" : "";
    line.className = warn ? "notice notice-warn" : "hint";
    line.hidden = !key;
  }

  function totalSize() {
    return inputs.reduce(function (sum, input) {
      var file = fileOf(input);
      return sum + (file ? file.size : 0);
    }, 0);
  }

  function drop(input, key) {
    input.value = "";
    // Кнопка «Добавить ещё документ» смотрит на заполненность поля.
    input.dispatchEvent(new Event("change"));
    say(input, key, true);
  }

  function loadImage(file) {
    return new Promise(function (resolve, reject) {
      var url = URL.createObjectURL(file);
      var image = new Image();
      image.onload = function () { URL.revokeObjectURL(url); resolve(image); };
      image.onerror = function () { URL.revokeObjectURL(url); reject(new Error("decode")); };
      image.src = url;
    });
  }

  function draw(image, side) {
    var scale = Math.min(1, side / Math.max(image.naturalWidth, image.naturalHeight));
    var canvas = document.createElement("canvas");
    canvas.width = Math.max(1, Math.round(image.naturalWidth * scale));
    canvas.height = Math.max(1, Math.round(image.naturalHeight * scale));
    var context = canvas.getContext("2d");
    // У JPEG нет прозрачности: без заливки фон логотипа стал бы чёрным.
    context.fillStyle = "#fff";
    context.fillRect(0, 0, canvas.width, canvas.height);
    context.drawImage(image, 0, 0, canvas.width, canvas.height);
    return canvas;
  }

  function encode(canvas, quality) {
    return new Promise(function (resolve, reject) {
      canvas.toBlob(function (blob) {
        if (blob) { resolve(blob); } else { reject(new Error("encode")); }
      }, "image/jpeg", quality);
    });
  }

  // Сперва снижаем качество, потом размер - пока не уложимся.
  function shrink(image, side, target) {
    var qualities = [0.85, 0.75, 0.65];
    var canvas = draw(image, side);
    function attempt(index) {
      return encode(canvas, qualities[index]).then(function (blob) {
        if (blob.size <= target || side < 500) { return blob; }
        if (index + 1 < qualities.length) { return attempt(index + 1); }
        return shrink(image, Math.round(side * 0.75), target);
      });
    }
    return attempt(0);
  }

  function replaceFile(input, blob, name) {
    var transfer = new DataTransfer();
    transfer.items.add(new File([blob], name.replace(/\.[^.]*$/, "") + ".jpg",
                                { type: "image/jpeg" }));
    input.files = transfer.files;
    if (!fileOf(input) || fileOf(input).size !== blob.size) { throw new Error("replace"); }
  }

  // Общий вес считаем, только когда все фото уже уменьшены: иначе снимок,
  // который ещё сжимается, засчитается целиком и вытеснит соседний.
  // Убираем самый тяжёлый файл: после сжатия это PDF или GIF.
  function checkTotal() {
    while (pending === 0 && totalSize() > TOTAL_MAX) {
      drop(inputs.reduce(function (heaviest, input) {
        var size = fileOf(input) ? fileOf(input).size : 0;
        return size > (fileOf(heaviest) ? fileOf(heaviest).size : 0) ? input : heaviest;
      }), "total");
    }
  }

  function check(input) {
    var file = fileOf(input);
    var rule = RULES[input.name];
    if (!file || !rule) { return; }
    say(input, "");

    if (!/^image\/(jpeg|png|webp)$/.test(file.type)) {
      if (file.size > rule.plainMax) { drop(input, "big"); } else { checkTotal(); }
      return;
    }
    if (file.size <= rule.target) { checkTotal(); return; }
    if (file.size > SOURCE_MAX) { drop(input, "big"); return; }

    pending += 1;
    say(input, "busy");
    loadImage(file).then(function (image) {
      return shrink(image, rule.side, rule.target);
    }).then(function (blob) {
      if (fileOf(input) !== file) { return; }  // успели выбрать другой файл
      replaceFile(input, blob, file.name);
      say(input, "ready");
    }).catch(function () {
      if (fileOf(input) === file) { drop(input, "broken"); }
    }).then(function () {
      pending -= 1;
      checkTotal();
      if (pending === 0 && sendWhenReady) {
        sendWhenReady = false;
        // Файл пришлось убрать - даём прочитать почему, а не отправляем молча.
        if (form.querySelector("[data-file-status].notice-warn:not([hidden])")) { return; }
        if (form.requestSubmit) { form.requestSubmit(); } else { form.submit(); }
      }
    });
  }

  inputs.forEach(function (input) {
    input.addEventListener("change", function () { check(input); });
    // После кнопки «Назад» браузер может вернуть выбранный файл сам.
    check(input);
  });

  form.addEventListener("submit", function (event) {
    if (pending > 0) {
      event.preventDefault();
      sendWhenReady = true;
    }
  });
})();
