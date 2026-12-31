// The online demo of Nanuk Sync. The page (app.js, unchanged) asks for /api/... addresses;
// this script answers them from the files of the build, and changes nothing. It is loaded
// as a classic script before the module, so that window.fetch is replaced in time.
//
// index.json says, for each request, which file answers: demo.js has no rule of its own.
// The key of a request is built with the one rule of build_demo.py: the method, the path,
// the query parameters sorted, without `lang`. The language of a request is the `lang` of
// the query, else the Accept-Language header, else English. Every file is resolved against
// the address of demo.js itself, so that the demo works in any folder.
(() => {
  "use strict";

  const here = new URL(".", document.currentScript.src);
  const realFetch = window.fetch.bind(window);

  // The texts of the demo, one object per language, same keys. The sentence that Python
  // needs (`ask`) lives in build_demo.py, inside the stored answers themselves.
  const TEXTS = {
    en: {
      banner: "Demo with invented data. Nothing leaves this page.",
      install: "Install Nanuk Sync",
      installUrl: "https://github.com/Tipiweb/nanuk-sync#install",
      independent: "Independent project, not affiliated with Polar Electro.",
      notFound: "This demo has no answer for this request.",
      closed: "This online demo changes nothing. Install Nanuk Sync to use it with your own watch.",
    },
    fr: {
      banner: "Démonstration avec des données inventées. Rien ne quitte cette page.",
      install: "Installer Nanuk Sync",
      installUrl: "https://github.com/Tipiweb/nanuk-sync/blob/main/README.fr.md#installer",
      independent: "Projet indépendant, non affilié à Polar Electro.",
      notFound: "Cette démonstration n'a pas de réponse pour cette demande.",
      closed:
        "Cette démonstration en ligne ne change rien. Installez Nanuk Sync pour l'utiliser avec votre propre montre.",
    },
  };

  let loading = null;
  function index() {
    return (loading ??= realFetch(new URL("index.json", here)).then(r => r.json()));
  }

  const reply = (status, value) =>
    new Response(JSON.stringify(value), { status, headers: { "Content-Type": "application/json" } });

  function languageOf(url, init) {
    const asked = new URL(url, here).searchParams.get("lang");
    if (asked) return asked;
    const header = new Headers(init && init.headers).get("Accept-Language");
    return header ? header.split(",")[0].split("-")[0].trim() : "en";
  }

  function keyOf(url, method) {
    // The one rule shared with build_demo.py: method, path, query sorted, without `lang`.
    const address = new URL(url, here);
    const params = [...address.searchParams.entries()]
      .filter(([name]) => name !== "lang")
      .sort(([a, x], [b, y]) => (a === b ? (x < y ? -1 : x > y ? 1 : 0) : a < b ? -1 : 1));
    const query = params.map(([name, value]) => `${name}=${value}`).join("&");
    return `${method} ${address.pathname}${query ? "?" + query : ""}`;
  }

  const fileOf = (entry, lang) => (typeof entry === "string" ? entry : entry[lang] ?? entry.en);

  window.fetch = async (input, init = {}) => {
    const method = (init.method ?? "GET").toUpperCase();
    const url = String(input);
    const lang = languageOf(url, init);
    const texts = TEXTS[lang] ?? TEXTS.en;
    const table = await index();
    const address = new URL(url, here);

    if (method === "GET") {
      if (address.pathname === "/backup.zip") return reply(503, { error: texts.closed });
      const entry = table[keyOf(url, method)];
      if (!entry) return reply(404, { error: texts.notFound });
      return realFetch(new URL(fileOf(entry, lang), here));
    }

    const entry = table[keyOf(url, method)];
    let body = null;
    try {
      body = JSON.parse(init.body);
    } catch {
      // Not JSON: refused like any other change.
    }
    if (entry && body) {
      // POST answer: the stored calculations of this device, one file per language.
      const group = await (await realFetch(new URL(fileOf(entry, lang), here))).json();
      const result = group[[body.metric, body.measure, body.period].join("/")];
      return result ? reply(200, result) : reply(404, { error: texts.notFound });
    }
    if (address.pathname.endsWith("/weight") && body && body.weigh === false) {
      // Stopping a weigh-in changes nothing: the state of the weigh-ins is answered.
      const state = table[keyOf(url, "GET")];
      if (state) return realFetch(new URL(fileOf(state, lang), here));
    }
    return reply(503, { error: texts.closed });
  };

  // The /export/... links of the page are absolute: a click listener in the capture phase
  // gives them the address of the stored file, and keeps the name of the download.
  document.addEventListener(
    "click",
    event => {
      const link = event.target.closest && event.target.closest("a[href^='/export/']");
      if (
        !link ||
        link.dataset.demo ||
        event.defaultPrevented ||
        event.button !== 0 ||
        event.metaKey ||
        event.ctrlKey ||
        event.shiftKey ||
        event.altKey
      ) {
        return;
      }
      event.preventDefault();
      const href = link.getAttribute("href");
      index().then(table => {
        const entry = table[keyOf(href, "GET")];
        if (entry) {
          link.href = new URL(fileOf(entry, languageOf(href)), here).href;
          link.download = new URL(href, here).pathname.split("/").pop();
        }
        link.dataset.demo = "1"; // the click below must not be caught again
        link.click();
      });
    },
    true,
  );

  // The banner: thin, above the page, in the language of the page, absent when printing
  // (demo.css). The language is the one app.js chooses — the stored choice, then the
  // languages of the browser — and document.documentElement.lang is followed.
  function chosenLanguage() {
    let stored = null;
    try {
      stored = localStorage.getItem("language");
    } catch {
      // Private mode: the languages of the browser decide.
    }
    const wanted = [stored, ...navigator.languages].map(l => l && l.split("-")[0]);
    return wanted.find(l => l && Object.hasOwn(TEXTS, l)) ?? "en";
  }

  let bannerLanguage = chosenLanguage();

  function renderBanner() {
    const texts = TEXTS[bannerLanguage] ?? TEXTS.en;
    let bar = document.getElementById("demo-banner");
    if (!bar) {
      bar = document.createElement("div");
      bar.id = "demo-banner";
      document.body.prepend(bar);
    }
    const link = document.createElement("a");
    link.href = texts.installUrl;
    link.textContent = texts.install;
    bar.replaceChildren(
      Object.assign(document.createElement("span"), { textContent: texts.banner + " " }),
      link,
      Object.assign(document.createElement("span"), { textContent: " · " + texts.independent }),
    );
  }

  new MutationObserver(() => {
    const lang = document.documentElement.lang;
    if (Object.hasOwn(TEXTS, lang) && lang !== bannerLanguage) {
      bannerLanguage = lang;
      if (document.body) renderBanner();
    }
  }).observe(document.documentElement, { attributes: true, attributeFilter: ["lang"] });

  if (document.body) renderBanner();
  else document.addEventListener("DOMContentLoaded", renderBanner);
})();
