(() => {
  'use strict';
  const selector = document.getElementById('ui-language');
  const key = 'irena.uiLanguage';
  let language = 'pl';
  try { if (localStorage.getItem(key) === 'en') language = 'en'; } catch { /* Storage is optional. */ }
  const bindings = new Map();
  const text = (pl, en) => language === 'en' ? en : pl;
  function bind(element, pl, en, attribute = '') {
    if (!bindings.has(element)) bindings.set(element, new Map());
    bindings.get(element).set(attribute, [pl, en]);
    if (attribute) element.setAttribute(attribute, text(pl, en));
    else element.textContent = text(pl, en);
  }
  selector.value = document.documentElement.lang = language;
  for (const attribute of ['', 'title', 'aria-label']) {
    const translation = attribute ? `data-en-${attribute}` : 'data-en';
    for (const element of document.querySelectorAll(`[${translation}]`)) {
      bind(element, attribute ? element.getAttribute(attribute) : element.textContent,
        element.getAttribute(translation), attribute);
    }
  }
  window.uiLanguage = { text, bind };
  selector.addEventListener('change', () => {
    language = document.documentElement.lang = selector.value;
    try { localStorage.setItem(key, language); } catch { /* Still works for this visit. */ }
    for (const [element, fields] of bindings) {
      for (const [attribute, pair] of fields) bind(element, ...pair, attribute);
    }
    document.dispatchEvent(new Event('uilanguagechange'));
  });
})();
