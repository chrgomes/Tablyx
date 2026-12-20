// Fills in the links from config.js, opens the mobile menu, and sets the year. No tracking, no cookies.
(function () {
  var cfg = window.TABLYX || {};
  var app = (cfg.APP_URL || '').replace(/\/+$/, '');
  document.querySelectorAll('[data-app]').forEach(function (a) {
    if (app) a.href = app + a.getAttribute('data-app');
  });
  document.querySelectorAll('[data-mail]').forEach(function (a) {
    if (!cfg.CONTACT_EMAIL) return;
    var subject = a.getAttribute('data-mail');
    a.href = 'mailto:' + cfg.CONTACT_EMAIL + (subject ? '?subject=' + encodeURIComponent(subject) : '');
    if (a.hasAttribute('data-mail-text')) a.textContent = cfg.CONTACT_EMAIL;
  });
  var toggle = document.querySelector('.nav-toggle');
  var menu = document.getElementById('menu');
  if (toggle && menu) {
    toggle.addEventListener('click', function () {
      var open = menu.classList.toggle('open');
      toggle.setAttribute('aria-expanded', open ? 'true' : 'false');
    });
    menu.querySelectorAll('a').forEach(function (a) {
      a.addEventListener('click', function () { menu.classList.remove('open'); toggle.setAttribute('aria-expanded', 'false'); });
    });
  }
  var y = document.getElementById('year');
  if (y) y.textContent = new Date().getFullYear();
})();
