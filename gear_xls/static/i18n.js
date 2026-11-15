(function () {
  "use strict";

  // Texts of the interface in the language of the session. The server puts them on the page
  // before every module (gear_xls/i18n.py: window.SCHEDGEN_I18N = {lang, texts}); a text has
  // named substitutions {name}. t() gives plain text (textContent, alert, title); html() is
  // for innerHTML: the text is escaped, the substituted values are HTML the caller made safe.

  var data = window.SCHEDGEN_I18N || {};
  var texts = data.texts || {};
  var lang = data.lang === "de" ? "de" : "ru";

  function lookup(key) {
    if (Object.prototype.hasOwnProperty.call(texts, key)) return texts[key];
    console.warn("i18n: no text for", key);
    return key;
  }

  function fill(template, params) {
    return template.replace(/\{(\w+)\}/g, function (match, name) {
      return params && Object.prototype.hasOwnProperty.call(params, name) ? String(params[name]) : match;
    });
  }

  function escapeHtml(value) {
    return String(value)
      .replace(/&/g, "&amp;")
      .replace(/</g, "&lt;")
      .replace(/>/g, "&gt;")
      .replace(/"/g, "&quot;")
      .replace(/'/g, "&#39;");
  }

  function t(key, params) {
    return fill(lookup(key), params);
  }

  function html(key, params) {
    return fill(escapeHtml(lookup(key)), params);
  }

  window.SchedGenI18n = {
    lang: lang,
    locale: lang === "de" ? "de-DE" : "ru-RU",
    t: t,
    html: html,
  };
})();
