/* Story data remains data when rendered into HTML templates. */
(() => {
  'use strict';
  const origins = new Set([
    window.location.origin, 'https://www.telugukathalu.in', 'https://telugukathalu.in',
    'https://pub-558b12062e854257a35815cd84959ad0.r2.dev'
  ]);
  function html(value) {
    return String(value ?? '').replace(/[&<>"']/g, c => ({
      '&': '&amp;', '<': '&lt;', '>': '&gt;', '"': '&quot;', "'": '&#39;'
    })[c]);
  }
  function media(value) {
    try {
      const url = new URL(String(value), window.location.origin);
      if (!origins.has(url.origin) || url.username || url.password ||
          !(url.protocol === 'https:' || url.origin === window.location.origin)) return '/static/icon-512.png';
      return url.href;
    } catch (_) { return '/static/icon-512.png'; }
  }
  function storyPath(value) {
    return /^[a-z0-9-]{1,180}$/i.test(String(value)) ? `/story/${value}/` : '/';
  }
  window.StorySecurity = Object.freeze({ html, media, storyPath });
})();
