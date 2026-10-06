// Screen theme, set before the page draws so it never flashes: the dark "space" theme by default, or the
// light one when this device chose "Bright screen" (user menu; kept in this browser only).
(function () {
  var root = document.documentElement;
  try {
    if (localStorage.getItem('aadhya-theme') === 'light') root.setAttribute('data-theme', 'light');
  } catch (e) { /* storage blocked: dark */ }
  // Printing always uses the bright colours: light text on a dropped dark background would print nearly blank.
  var before = null;
  window.addEventListener('beforeprint', function () {
    before = root.getAttribute('data-theme');
    root.setAttribute('data-theme', 'light');
  });
  window.addEventListener('afterprint', function () {
    if (before === 'light') return;
    root.removeAttribute('data-theme');
  });
})();
