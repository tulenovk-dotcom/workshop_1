/* Каталог: карта мест занятий и «Найти ближайшие ко мне».
 *
 * Над каталогом переключатель «Список / Карта». Карта встаёт на место
 * карточек. До нажатия ни библиотека карты, ни картинки OpenStreetMap не
 * загружаются. На карте те же места, что нашлись по фильтрам: и каталог, и
 * блок продвижения. Места без точки остаются только в списке, под картой
 * сказано, сколько их.
 *
 * Близкие места собраны в кружок с числом: нажатие приближает карту. Метка
 * одного места открывает снизу его карточку. Если места стоят в одной точке
 * и приближать некуда, снизу открываются карточки всех.
 *
 * «Ближайшие» спрашивают у браузера, где человек находится, и пересортируют
 * список по расстоянию. Расстояние считается здесь же, в браузере: место
 * человека на сайт не отправляется и нигде не хранится.
 */
(function () {
  "use strict";

  var tools = document.querySelector("[data-map-tools]");
  var box = document.getElementById("catalog-map");
  var view = document.querySelector("[data-map-view]");
  // Каталог - список под картой. Брать «первый список на странице» нельзя:
  // перед ним может стоять блок продвижения со своими карточками, и карта
  // тогда показывает только платные места.
  var list = document.querySelector("[data-catalog-list]");
  if (!tools || !box || !view || !list) { return; }

  var text = tools.dataset;
  var listButton = tools.querySelector("[data-view='list']");
  var mapButton = tools.querySelector("[data-view='map']");
  var sheet = view.querySelector("[data-map-sheet]");
  var note = view.querySelector("[data-map-note]");
  var nearButton = tools.querySelector("[data-near-me]");
  var status = tools.querySelector("[data-map-status]");
  // Ни у одного найденного места нет точки - кнопки карты бесполезны,
  // не показываем их совсем.
  if (!document.querySelector(".provider-card[data-lat]")) { return; }
  tools.hidden = false;

  // Цвета берём из токенов сайта, а не пишем здесь свои.
  var css = window.getComputedStyle(document.documentElement);
  var ACCENT = css.getPropertyValue("--accent").trim() || "#22333f";
  var SURFACE = css.getPropertyValue("--surface").trim() || "#ffffff";

  var map = null;
  var layer = null;       // кружки и метки, перерисовываются при приближении
  var selected = null;    // номер места, чья карточка открыта снизу
  var youMarker = null;
  var you = null;

  function say(message) { status.textContent = message || ""; }

  // Карточки самого каталога. Их и только их можно переставлять: карточки
  // блока продвижения куплены на верх страницы и остаются на месте.
  function listCards() {
    return Array.prototype.slice.call(list.querySelectorAll(".provider-card"));
  }

  // Все найденные места на странице, вместе с блоком продвижения. Платное
  // место - такое же найденное, и на карте ему место наравне с остальными.
  function allCards() {
    return Array.prototype.slice.call(
      document.querySelectorAll(".provider-card"));
  }

  function point(card) {
    var lat = parseFloat(card.dataset.lat);
    var lng = parseFloat(card.dataset.lng);
    return isNaN(lat) || isNaN(lng) ? null : [lat, lng];
  }

  // Расстояние по поверхности Земли, в километрах.
  function distanceKm(a, b) {
    var rad = Math.PI / 180;
    var dLat = (b[0] - a[0]) * rad;
    var dLng = (b[1] - a[1]) * rad;
    var h = Math.sin(dLat / 2) * Math.sin(dLat / 2) +
      Math.cos(a[0] * rad) * Math.cos(b[0] * rad) *
      Math.sin(dLng / 2) * Math.sin(dLng / 2);
    return 6371 * 2 * Math.atan2(Math.sqrt(h), Math.sqrt(1 - h));
  }

  function formatKm(km) {
    var value = km < 10 ? km.toFixed(1) : String(Math.round(km));
    return text.textKm.replace("%s", value.replace(".", ","));
  }

  function loadLeaflet() {
    if (window.L) { return Promise.resolve(); }
    return new Promise(function (resolve, reject) {
      var css = document.createElement("link");
      css.rel = "stylesheet";
      css.href = text.leafletCss;
      document.head.appendChild(css);
      var script = document.createElement("script");
      script.src = text.leafletJs;
      script.onload = resolve;
      script.onerror = reject;
      document.head.appendChild(script);
    });
  }

  // Карточка снизу собирается из частей карточки каталога: фото, название,
  // вид места, методы, цена и кнопка связи. Кнопка та же самая, поэтому
  // нажатия попадают в счётчик, как из списка.
  function sheetCard(card) {
    var item = document.createElement("div");
    item.className = "map-card";
    [".logo-img", ".pc-name", ".badges + .pc-line", ".pc-city", ".pc-distance",
     ".badges", ".pc-price", ".btn-cta", ".pc-more"].forEach(function (selector) {
      var part = card.querySelector(selector);
      if (!part) { return; }
      // «Позвонить» - кнопка внутри формы, без формы она не работает.
      var form = part.closest("form");
      item.appendChild((form || part).cloneNode(true));
    });
    return item;
  }

  function closeSheet() {
    sheet.hidden = true;
    sheet.textContent = "";
    if (selected !== null) { selected = null; draw(); }
  }

  function openSheet(cards, at) {
    selected = cards.length === 1 ? cards[0].dataset.providerId : null;
    sheet.textContent = "";
    var close = document.createElement("button");
    close.type = "button";
    close.className = "map-sheet-close";
    close.setAttribute("aria-label", text.textClose);
    close.textContent = "\u00d7";
    close.addEventListener("click", closeSheet);
    sheet.appendChild(close);
    cards.forEach(function (card) { sheet.appendChild(sheetCard(card)); });
    sheet.hidden = false;
    sheet.scrollTop = 0;
    draw();
    // Метка не должна оказаться под карточкой: ставим её в середину той
    // части карты, что осталась видна.
    var free = Math.max(box.clientHeight - sheet.offsetHeight, 90);
    var pos = map.latLngToContainerPoint(at);
    map.panBy([pos.x - box.clientWidth / 2, pos.y - (free / 2 + 10)]);
  }

  function buildMap() {
    map = window.L.map(box, { scrollWheelZoom: false, zoomSnap: 0.25 });
    // Адреса с буквами a, b, c, а не общий tile.openstreetmap.org: 24.12.2026
    // с компьютера владельца общий адрес не открывался, и вместо карты было
    // серое поле с точками. С буквами картинки приходили.
    window.L.tileLayer("https://{s}.tile.openstreetmap.org/{z}/{x}/{y}.png", {
      subdomains: "abc",
      maxZoom: 19,
      attribution: '&copy; <a href="https://www.openstreetmap.org/copyright">OpenStreetMap</a>'
    }).addTo(map);

    map.attributionControl.setPosition("topright");
    layer = window.L.layerGroup().addTo(map);
    map.on("zoomend", draw);
    map.on("click", closeSheet);
    fitView();
    draw();
  }

  // Места, что на экране ближе 44 точек друг к другу, собираются вместе.
  function groups() {
    var zoom = map.getZoom();
    var left = allCards().filter(point).map(function (card) {
      return { card: card, at: point(card), px: map.project(point(card), zoom) };
    });
    var result = [];
    while (left.length) {
      var first = left[0];
      var near = [], rest = [];
      left.forEach(function (item) {
        (item.px.distanceTo(first.px) < 44 ? near : rest).push(item);
      });
      result.push(near);
      left = rest;
    }
    return result;
  }

  function draw() {
    if (!map || !layer) { return; }
    layer.clearLayers();
    groups().forEach(function (items) {
      var bounds = window.L.latLngBounds(items.map(function (i) { return i.at; }));
      var one = items.length === 1;
      var size = one ? 30 : Math.min(30 + items.length * 0.5, 52);
      var label = one
        ? items[0].card.querySelector(".pc-name").textContent.trim()
        : text.textCount.replace("%s", items.length);
      var active = one && items[0].card.dataset.providerId === selected;
      var marker = window.L.marker(one ? items[0].at : bounds.getCenter(), {
        title: label,
        alt: label,
        zIndexOffset: active ? 1000 : 0,
        icon: window.L.divIcon({
          className: one ? "map-pin" + (active ? " is-active" : "") : "map-group",
          html: one ? "<span></span>" : "<span>" + items.length + "</span>",
          iconSize: [size, size],
          iconAnchor: one ? [size / 2, size] : [size / 2, size / 2]
        })
      });
      marker.on("click", function () {
        var target = map.getBoundsZoom(bounds, false, window.L.point(80, 80));
        if (one || map.getZoom() >= 17 || target <= map.getZoom()) {
          openSheet(items.map(function (i) { return i.card; }), marker.getLatLng());
        } else {
          closeSheet();
          map.fitBounds(bounds, { padding: [40, 40], maxZoom: 17 });
        }
      });
      marker.addTo(layer);
    });
  }

  function fitView() {
    if (!map) { return; }
    var points = allCards().map(point).filter(Boolean);
    if (you) {
      // С местом человека: он и три ближайших к нему, а не вся страна.
      points.sort(function (a, b) { return distanceKm(you, a) - distanceKm(you, b); });
      points = [you].concat(points.slice(0, 3));
      if (!youMarker) {
        youMarker = window.L.circleMarker(you, {
          radius: 7, weight: 3, color: ACCENT, fillColor: SURFACE, fillOpacity: 1
        }).bindTooltip(text.textYou).addTo(map);
      } else {
        youMarker.setLatLng(you);
      }
    }
    if (!points.length) {
      map.setView([48.0, 67.0], 4);
      say(text.textNone);
    } else if (points.length === 1) {
      map.setView(points[0], 14);
    } else {
      map.fitBounds(points, { padding: [24, 24], maxZoom: 15 });
    }
  }

  function showNote() {
    var all = allCards();
    var onMap = all.filter(point).length;
    note.hidden = onMap === all.length;
    note.textContent = text.textPartial
      .replace("%s", onMap).replace("%s", all.length);
  }

  function setOpen(open) {
    view.hidden = !open;
    // Карточки прячет класс, а не hidden: hidden на них ставит
    // catalog-more.js, и снять его здесь значило бы открыть весь список.
    document.documentElement.classList.toggle("map-open", open);
    listButton.setAttribute("aria-pressed", open ? "false" : "true");
    mapButton.setAttribute("aria-pressed", open ? "true" : "false");
  }

  listButton.addEventListener("click", function () { setOpen(false); });

  mapButton.addEventListener("click", function () {
    if (!view.hidden) { return; }
    setOpen(true);
    showNote();
    loadLeaflet().then(function () {
      if (view.hidden) { return; }
      if (!map) { buildMap(); } else { map.invalidateSize(); }
    }).catch(function () { setOpen(false); });
  });

  function sortByDistance() {
    // Расстояние подписываем всем, включая платные карточки...
    allCards().forEach(function (card) {
      var p = point(card);
      card._km = p ? distanceKm(you, p) : Infinity;
      var label = card.querySelector("[data-distance]");
      if (label) {
        label.hidden = !p;
        label.textContent = p ? formatKm(card._km) : "";
      }
    });
    // ...а переставляем только сам каталог.
    var all = listCards();
    all.sort(function (a, b) { return a._km - b._km; });
    all.forEach(function (card) { list.appendChild(card); });
    // catalog-more.js пересчитает, какие карточки показывать после сортировки.
    document.dispatchEvent(new Event("catalog:sorted"));
  }

  nearButton.addEventListener("click", function () {
    if (!navigator.geolocation) { say(text.textDenied); return; }
    nearButton.disabled = true;
    say(text.textLocating);
    navigator.geolocation.getCurrentPosition(function (pos) {
      nearButton.disabled = false;
      you = [pos.coords.latitude, pos.coords.longitude];
      sortByDistance();
      say(text.textSorted);
      if (map) { closeSheet(); fitView(); }
    }, function () {
      nearButton.disabled = false;
      say(text.textDenied);
    }, { enableHighAccuracy: false, timeout: 15000, maximumAge: 300000 });
  });
})();
