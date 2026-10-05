// Screen theme, set before the page draws so it never flashes: the dark "space" theme by default, or the
// light one when this device chose "Bright screen" (user menu; kept in this browser only).
(function () {
  try {
    if (localStorage.getItem('aadhya-theme') === 'light') document.documentElement.setAttribute('data-theme', 'light');
  } catch (e) { /* storage blocked: dark */ }
})();
