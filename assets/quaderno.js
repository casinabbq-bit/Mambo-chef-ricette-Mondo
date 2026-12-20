/* Quaderno Mambo — strumenti per cucinare: porzioni, checklist, timer,
   preferite e filtri. Nessun dato lascia il browser. */
(function () {
  "use strict";

  var FRACTIONS = { "¼": 0.25, "½": 0.5, "¾": 0.75, "⅓": 1 / 3, "⅔": 2 / 3, "⅛": 0.125 };

  function parseNumberToken(token) {
    token = String(token).trim();
    var mixed = token.match(/^(\d+)\s+(\d+)\s*\/\s*(\d+)$/);
    if (mixed) return parseInt(mixed[1], 10) + parseInt(mixed[2], 10) / parseInt(mixed[3], 10);
    var frac = token.match(/^(\d+)\s*\/\s*(\d+)$/);
    if (frac) return parseInt(frac[1], 10) / parseInt(frac[2], 10);
    var uni = token.match(/^(\d+)?\s*([¼½¾⅓⅔⅛])$/);
    if (uni) return (uni[1] ? parseInt(uni[1], 10) : 0) + FRACTIONS[uni[2]];
    var num = parseFloat(token.replace(",", "."));
    return isNaN(num) ? null : num;
  }

  var NUM = "(?:\\d+\\s+\\d+\\s*\\/\\s*\\d+|\\d+\\s*\\/\\s*\\d+|\\d*\\s*[¼½¾⅓⅔⅛]|\\d+(?:[.,]\\d+)?)";

  function parseQuantity(text) {
    var match = String(text).trim().match(
      new RegExp("^(circa\\s+)?(" + NUM + ")(?:\\s*[-–]\\s*(" + NUM + "))?\\s*(.*)$", "i")
    );
    if (!match) return null;
    var first = parseNumberToken(match[2]);
    var second = match[3] ? parseNumberToken(match[3]) : null;
    if (first === null || (match[3] && second === null)) return null;
    return { circa: !!match[1], values: second === null ? [first] : [first, second], suffix: match[4] || "" };
  }

  function formatValue(value, suffix) {
    var metric = /^(g|ml|kg|l)\b/i.test(suffix || "");
    if (metric && value >= 20) return String(Math.round(value / 5) * 5);
    if (metric && value >= 10) return String(Math.round(value));
    var rounded = Math.round(value * 4) / 4;
    var whole = Math.floor(rounded);
    var rest = rounded - whole;
    var glyph = { "0.25": "¼", "0.5": "½", "0.75": "¾" }[String(rest)];
    if (glyph) return (whole ? whole + " " : "") + glyph;
    if (Math.abs(rounded - Math.round(rounded)) < 0.01) return String(Math.round(rounded));
    return String(Math.round(rounded * 10) / 10).replace(".", ",");
  }

  function scaleQuantityText(text, factor) {
    var parsed = parseQuantity(text);
    if (!parsed || !factor || factor === 1) return text;
    var scaled = parsed.values.map(function (value) {
      return formatValue(value * factor, parsed.suffix);
    });
    return (parsed.circa ? "circa " : "") + scaled.join("-") + (parsed.suffix ? " " + parsed.suffix : "");
  }

  function parseDurationSeconds(text) {
    var value = String(text || "").toLowerCase()
      // In un intervallo (es. 25-30 minuti) il timer parte dal valore
      // più basso: meglio controllare prima che cuocere troppo.
      .replace(/(\d+(?:[.,]\d+)?)\s*[-–]\s*\d+(?:[.,]\d+)?\s*(ora|ore|minuti|minuto|min|secondi|secondo|sec)\b/g, "$1 $2");
    var hours = value.match(/(\d+(?:[.,]\d+)?)\s*(?:ora|ore|h)\b/);
    var minutes = value.match(/(\d+(?:[.,]\d+)?)\s*(?:minuti|minuto|min)\b/);
    var seconds = value.match(/(\d+(?:[.,]\d+)?)\s*(?:secondi|secondo|sec)\b/);
    if (!hours && !minutes && !seconds) return null;
    var total = 0;
    if (hours) total += parseFloat(hours[1].replace(",", ".")) * 3600;
    if (minutes) total += parseFloat(minutes[1].replace(",", ".")) * 60;
    if (seconds) total += parseFloat(seconds[1].replace(",", "."));
    return total > 0 ? Math.round(total) : null;
  }

  function normalize(value) {
    return String(value || "").toLowerCase().normalize("NFD").replace(/[̀-ͯ]/g, "").trim();
  }

  function storageGet(key, fallback) {
    try {
      var raw = window.localStorage.getItem(key);
      return raw ? JSON.parse(raw) : fallback;
    } catch (error) { return fallback; }
  }
  function storageSet(key, value) {
    try { window.localStorage.setItem(key, JSON.stringify(value)); } catch (error) { /* modalità privata */ }
  }

  /* ---------- Homepage: ricerca, filtri, preferite ---------- */
  function initHome() {
    var list = document.getElementById("recipe-list");
    if (!list) return;
    var search = document.getElementById("recipe-search-input");
    var category = document.getElementById("category-filter");
    var difficulty = document.getElementById("difficulty-filter");
    var maxTime = document.getElementById("time-filter");
    var sort = document.getElementById("sort-filter");
    var favoritesOnly = document.getElementById("favorites-filter");
    var reset = document.getElementById("reset-search");
    var count = document.getElementById("search-count");
    var noResults = document.getElementById("no-results");
    var cards = Array.prototype.slice.call(list.querySelectorAll(".recipe-card"));
    var favorites = storageGet("quaderno-favorites", []);

    function paintFavorites() {
      cards.forEach(function (card) {
        var button = card.querySelector("[data-favorite]");
        if (!button) return;
        var active = favorites.indexOf(button.getAttribute("data-favorite")) !== -1;
        button.setAttribute("aria-pressed", active ? "true" : "false");
        button.textContent = active ? "★ Preferita" : "☆ Preferita";
        card.dataset.favorite = active ? "1" : "";
      });
    }

    function apply() {
      var terms = normalize(search && search.value).split(/\s+/).filter(Boolean);
      var selectedCategory = normalize(category && category.value);
      var selectedDifficulty = normalize(difficulty && difficulty.value);
      var limit = maxTime && maxTime.value ? parseInt(maxTime.value, 10) : null;
      var visible = 0;
      cards.forEach(function (card) {
        var text = normalize(card.dataset.search);
        var categories = (card.dataset.categories || "").split("|").map(normalize);
        var show = terms.every(function (term) { return text.indexOf(term) !== -1; });
        if (selectedCategory && categories.indexOf(selectedCategory) === -1) show = false;
        if (selectedDifficulty && normalize(card.dataset.difficulty) !== selectedDifficulty) show = false;
        if (limit !== null && parseInt(card.dataset.totalMinutes || "9999", 10) > limit) show = false;
        if (favoritesOnly && favoritesOnly.checked && !card.dataset.favorite) show = false;
        card.hidden = !show;
        if (show) visible += 1;
      });
      if (count) count.textContent = visible === 1 ? "1 ricetta trovata" : visible + " ricette trovate";
      if (noResults) noResults.hidden = visible !== 0;
      var filtering = terms.length > 0 || selectedCategory || selectedDifficulty ||
        limit !== null || (favoritesOnly && favoritesOnly.checked);
      document.querySelectorAll(".quick-recipes, .method").forEach(function (section) {
        section.hidden = !!filtering;
      });
    }

    function applySort() {
      var mode = sort ? sort.value : "recenti";
      var sorted = cards.slice().sort(function (a, b) {
        if (mode === "veloci") return (parseInt(a.dataset.totalMinutes || "9999", 10) - parseInt(b.dataset.totalMinutes || "9999", 10));
        if (mode === "az") return String(a.dataset.title || "").localeCompare(String(b.dataset.title || ""), "it");
        return String(b.dataset.date || "").localeCompare(String(a.dataset.date || ""));
      });
      sorted.forEach(function (card) { list.appendChild(card); });
    }

    cards.forEach(function (card) {
      var button = card.querySelector("[data-favorite]");
      if (!button) return;
      button.addEventListener("click", function () {
        var id = button.getAttribute("data-favorite");
        var index = favorites.indexOf(id);
        if (index === -1) favorites.push(id); else favorites.splice(index, 1);
        storageSet("quaderno-favorites", favorites);
        paintFavorites();
        apply();
      });
    });
    [search, category, difficulty, maxTime, favoritesOnly].forEach(function (field) {
      if (!field) return;
      field.addEventListener("input", apply);
      field.addEventListener("change", apply);
      field.addEventListener("keyup", apply);
    });
    if (sort) sort.addEventListener("change", function () { applySort(); apply(); });
    if (reset) reset.addEventListener("click", function () {
      [search, category, difficulty, maxTime].forEach(function (field) { if (field) field.value = ""; });
      if (favoritesOnly) favoritesOnly.checked = false;
      if (sort) sort.value = "recenti";
      applySort(); apply();
      if (search) search.focus();
    });
    paintFavorites();
    apply();
  }

  /* ---------- Pagina ricetta: porzioni, checklist, timer ---------- */
  function findSectionList(headingText) {
    var headings = document.querySelectorAll(".post-content h2");
    for (var i = 0; i < headings.length; i += 1) {
      if (normalize(headings[i].textContent).indexOf(headingText) !== -1) {
        var node = headings[i].nextElementSibling;
        while (node && node.tagName !== "UL" && node.tagName !== "OL" && node.tagName !== "H2") node = node.nextElementSibling;
        return node && (node.tagName === "UL" || node.tagName === "OL") ? node : null;
      }
    }
    return null;
  }

  function initRecipe() {
    var article = document.querySelector("[data-recipe]");
    if (!article) return;
    var base = parseFloat(article.getAttribute("data-servings-base"));
    var unit = article.getAttribute("data-servings-unit") || "porzioni";
    var ingredientList = findSectionList("ingredienti");
    var items = ingredientList ? Array.prototype.slice.call(ingredientList.querySelectorAll(":scope > li")) : [];
    var originals = items.map(function (item) {
      var strong = item.querySelector("strong");
      return strong ? strong.textContent : null;
    });

    items.forEach(function (item, index) {
      var label = document.createElement("label");
      label.className = "ingredient-check";
      var box = document.createElement("input");
      box.type = "checkbox";
      box.setAttribute("aria-label", "Segna ingrediente " + (index + 1) + " come pronto");
      box.addEventListener("change", function () { item.classList.toggle("is-done", box.checked); });
      label.appendChild(box);
      item.insertBefore(label, item.firstChild);
    });

    var current = base;
    var valueEl = document.getElementById("servings-value");
    function renderServings() {
      if (valueEl) valueEl.textContent = formatValue(current, "") + " " + unit;
      var factor = base ? current / base : 1;
      items.forEach(function (item, index) {
        var strong = item.querySelector("strong");
        if (strong && originals[index]) strong.textContent = scaleQuantityText(originals[index], factor);
      });
    }
    var minus = document.getElementById("servings-minus");
    var plus = document.getElementById("servings-plus");
    if (minus) minus.addEventListener("click", function () { current = Math.max(1, current - 1); renderServings(); });
    if (plus) plus.addEventListener("click", function () { current = Math.min(base * 3, current + 1); renderServings(); });
    renderServings();

    var copyButton = document.getElementById("copy-ingredients");
    if (copyButton) copyButton.addEventListener("click", function () {
      var title = document.querySelector(".post-title");
      var lines = items.map(function (item) { return "- " + item.textContent.replace(/\s+/g, " ").trim(); });
      var text = (title ? title.textContent.trim() + "\n" : "") +
        "Quantità per " + formatValue(current, "") + " " + unit + "\n" + lines.join("\n");
      function done() { copyButton.textContent = "Ingredienti copiati"; setTimeout(function () { copyButton.textContent = "Copia ingredienti"; }, 2000); }
      if (navigator.clipboard && navigator.clipboard.writeText) {
        navigator.clipboard.writeText(text).then(done, function () { window.prompt("Copia gli ingredienti:", text); });
      } else {
        window.prompt("Copia gli ingredienti:", text);
      }
    });

    var wakeButton = document.getElementById("wake-lock");
    if (wakeButton) {
      if (!("wakeLock" in navigator)) {
        wakeButton.hidden = true;
      } else {
        var lock = null;
        wakeButton.addEventListener("click", function () {
          if (lock) {
            lock.release(); lock = null; wakeButton.textContent = "Schermo sempre acceso";
            wakeButton.setAttribute("aria-pressed", "false");
          } else {
            navigator.wakeLock.request("screen").then(function (sentinel) {
              lock = sentinel;
              wakeButton.textContent = "Schermo acceso: tocca per spegnere";
              wakeButton.setAttribute("aria-pressed", "true");
              sentinel.addEventListener("release", function () { lock = null; });
            }).catch(function () { wakeButton.hidden = true; });
          }
        });
      }
    }

    /* Passaggi come schede con spunta e timer */
    var content = document.querySelector(".post-content");
    if (!content) return;
    var stepHeadings = Array.prototype.slice.call(content.querySelectorAll("h3")).filter(function (h) {
      return /^passaggio\s+\d+/i.test(h.textContent.trim());
    });
    var progress = document.getElementById("steps-progress");
    function paintProgress() {
      if (!progress) return;
      var done = content.querySelectorAll(".step-card.is-done").length;
      progress.textContent = done + " di " + stepHeadings.length + " passaggi completati";
    }
    stepHeadings.forEach(function (heading) {
      var card = document.createElement("section");
      card.className = "step-card";
      heading.parentNode.insertBefore(card, heading);
      card.appendChild(heading);
      var node = card.nextSibling;
      while (node && !(node.nodeType === 1 && (node.tagName === "H2" || node.tagName === "H3"))) {
        var next = node.nextSibling;
        card.appendChild(node);
        node = next;
      }
      var controls = document.createElement("div");
      controls.className = "step-controls";
      var label = document.createElement("label");
      var box = document.createElement("input");
      box.type = "checkbox";
      label.appendChild(box);
      label.appendChild(document.createTextNode(" Fatto"));
      box.addEventListener("change", function () { card.classList.toggle("is-done", box.checked); paintProgress(); });
      controls.appendChild(label);

      var detail = Array.prototype.slice.call(card.querySelectorAll("p")).filter(function (p) {
        return /Tempo:/i.test(p.textContent);
      })[0];
      var seconds = detail ? parseDurationSeconds(detail.textContent.split("|")[0]) : null;
      if (seconds && seconds >= 10) {
        var timer = document.createElement("button");
        timer.type = "button";
        timer.className = "timer-button";
        var remaining = seconds;
        var interval = null;
        function paintTimer() {
          var m = Math.floor(remaining / 60);
          var s = remaining % 60;
          timer.textContent = (interval ? "Pausa · " : "Timer · ") + m + ":" + (s < 10 ? "0" : "") + s;
        }
        timer.addEventListener("click", function () {
          if (interval) { clearInterval(interval); interval = null; paintTimer(); return; }
          if (remaining <= 0) remaining = seconds;
          interval = setInterval(function () {
            remaining -= 1;
            if (remaining <= 0) {
              clearInterval(interval); interval = null; remaining = 0;
              timer.textContent = "Tempo scaduto — controlla il passaggio";
              card.classList.add("timer-done");
              if (navigator.vibrate) navigator.vibrate([200, 100, 200]);
              return;
            }
            paintTimer();
          }, 1000);
          paintTimer();
        });
        paintTimer();
        controls.appendChild(timer);
      }
      card.appendChild(controls);
    });
    paintProgress();
  }

  if (typeof document !== "undefined") {
    if (document.readyState === "loading") {
      document.addEventListener("DOMContentLoaded", function () { initHome(); initRecipe(); });
    } else { initHome(); initRecipe(); }
  }
  if (typeof module !== "undefined" && module.exports) {
    module.exports = { parseQuantity: parseQuantity, scaleQuantityText: scaleQuantityText, parseDurationSeconds: parseDurationSeconds };
  }
})();
