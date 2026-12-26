/* «Сохранить» и «Поделиться».
 *
 * Сохранённые места лежат в самом браузере (localStorage), без регистрации
 * и без cookie. На сервер номера карточек уходят только затем, чтобы
 * получить их названия и цены для страницы /saved, и там не записываются.
 *
 * Ссылка на список выглядит как /saved#203-55-187. Часть после решётки
 * браузер серверу не отправляет, поэтому в журналы список не попадает.
 *
 * Без скриптов или без хранилища (бывает в закрытых вкладках) кнопок нет:
 * они появляются, только когда точно сработают.
 */
(function () {
  "use strict";

  var KEY = "erekshe.saved";
  var LIMIT = 20;
  var root = document.getElementById("saved-config");
  if (!root) { return; }

  function parse(text) {
    var seen = [];
    (String(text || "").match(/\d{1,9}/g) || []).forEach(function (id) {
      if (seen.indexOf(id) === -1) { seen.push(id); }
    });
    return seen.slice(0, LIMIT);
  }

  function read() {
    try { return parse(window.localStorage.getItem(KEY)); } catch (e) { return []; }
  }

  function write(ids) {
    try { window.localStorage.setItem(KEY, ids.join("-")); return true; } catch (e) { return false; }
  }

  // Проверяем запись сразу: кнопка, которая не запоминает, хуже её отсутствия.
  var works = write(read());

  function each(selector, action) {
    Array.prototype.forEach.call(document.querySelectorAll(selector), action);
  }

  var toast = null;
  var toastTimer = 0;
  function say(text) {
    if (!toast) {
      toast = document.createElement("p");
      toast.className = "toast";
      toast.setAttribute("role", "status");
      document.body.appendChild(toast);
    }
    toast.textContent = text;
    toast.classList.add("is-visible");
    clearTimeout(toastTimer);
    toastTimer = setTimeout(function () { toast.classList.remove("is-visible"); }, 3500);
  }

  function paint() {
    var ids = read();
    each("[data-save]", function (button) {
      var on = ids.indexOf(button.getAttribute("data-save")) !== -1;
      button.hidden = !works;
      button.setAttribute("aria-pressed", on ? "true" : "false");
      var label = button.querySelector("[data-save-label]");
      if (label) { label.textContent = on ? root.dataset.saved : root.dataset.save; }
    });
    each("[data-saved-link]", function (link) {
      link.hidden = !ids.length;
      link.querySelector("[data-saved-count]").textContent = ids.length;
    });
  }

  function toggle(id) {
    var ids = read();
    var at = ids.indexOf(id);
    if (at !== -1) {
      ids.splice(at, 1);
    } else if (ids.length >= LIMIT) {
      say(root.dataset.full);
      return;
    } else {
      ids.push(id);
    }
    write(ids);
    paint();
  }

  function whatsapp(text) {
    return "https://wa.me/?text=" + encodeURIComponent(text);
  }

  document.addEventListener("click", function (event) {
    if (!event.target.closest) { return; }
    var save = event.target.closest("[data-save]");
    if (save) { toggle(save.getAttribute("data-save")); return; }

    var share = event.target.closest("[data-share]");
    if (!share) { return; }
    var url = window.location.origin + share.getAttribute("data-share");
    var title = share.getAttribute("data-title");
    if (navigator.share) {
      // Отказ человека от отправки приходит как ошибка - это не поломка.
      navigator.share({ title: title, url: url }).catch(function () {});
    } else {
      window.open(whatsapp(title + "\n" + url), "_blank", "noopener");
    }
  });

  // Другая вкладка изменила список или страницу вернули кнопкой «назад».
  window.addEventListener("storage", paint);
  window.addEventListener("pageshow", paint);
  each("[data-share]", function (button) { button.hidden = false; });
  paint();

  /* --- Страница /saved --- */

  var page = document.getElementById("saved-page");
  if (!page) { return; }
  var list = document.getElementById("saved-list");

  function show(name) {
    each("[data-saved-state]", function (block) {
      block.hidden = block.getAttribute("data-saved-state").split(" ").indexOf(name) === -1;
    });
  }

  function load() {
    var shared = parse(window.location.hash);
    var foreign = shared.length > 0;
    var ids = foreign ? shared : read();
    list.textContent = "";
    if (!ids.length) { show("empty"); return; }
    show("loading");

    var body = new FormData();
    body.append("ids", ids.join("-"));
    fetch(page.dataset.source, { method: "POST", body: body, credentials: "same-origin" })
      .then(function (response) {
        if (!response.ok) { throw new Error(response.status); }
        return response.text();
      })
      .then(function (html) {
        list.innerHTML = html;
        var found = [];
        each("#saved-list [data-save]", function (button) {
          found.push(button.getAttribute("data-save"));
        });
        // Карточку убрали с сайта - убираем и из своего списка.
        if (!foreign) {
          write(read().filter(function (id) {
            return ids.indexOf(id) === -1 || found.indexOf(id) !== -1;
          }));
        }
        paint();
        show(!found.length ? "empty" : (foreign ? "shared" : "own"));
      })
      .catch(function () { show("error"); });
  }

  // Ссылку собираем в момент нажатия: часть мест могли уже убрать.
  document.getElementById("saved-send").addEventListener("click", function (event) {
    var ids = read();
    if (!ids.length) { event.preventDefault(); say(root.dataset.none); return; }
    this.href = whatsapp(page.dataset.message + "\n" + window.location.origin +
      page.dataset.url + "#" + ids.join("-"));
  });

  document.getElementById("saved-keep").addEventListener("click", function () {
    var ids = read();
    var skipped = false;
    // Берём только показанные места: в старой ссылке могут быть и убранные.
    each("#saved-list [data-save]", function (button) {
      var id = button.getAttribute("data-save");
      if (ids.indexOf(id) !== -1) { return; }
      if (ids.length >= LIMIT) { skipped = true; return; }
      ids.push(id);
    });
    write(ids);
    paint();
    say(skipped ? root.dataset.full : root.dataset.kept);
  });

  document.getElementById("saved-retry").addEventListener("click", load);
  window.addEventListener("hashchange", load);
  load();
})();
