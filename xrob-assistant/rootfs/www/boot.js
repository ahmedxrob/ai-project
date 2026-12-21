/* XROB 2.0.1 startup watchdog. Loaded before app.js so failures stay visible. */
(() => {
  const status = document.getElementById('api-status');
  const panel = document.getElementById('boot-error');
  const message = document.getElementById('boot-error-message');
  const show = (text) => {
    if (status) status.textContent = 'Startup problem · retry';
    if (message) message.textContent = String(text || 'The dashboard did not finish starting.');
    if (panel) panel.hidden = false;
  };
  window.__xrobBootShowError = show;
  window.__xrobAppReady = false;
  window.__xrobBootTimer = window.setTimeout(() => {
    if (!window.__xrobAppReady) {
      show('The dashboard JavaScript did not finish loading. Refresh the page; if this continues, check the XROB add-on log and confirm that /static/app.js returns HTTP 200.');
    } else if (status && status.textContent === 'Connecting…') {
      show('The dashboard loaded, but the API did not respond within 12 seconds. Check the XROB add-on log, then retry.');
    }
  }, 12000);
  window.addEventListener('error', (event) => {
    if (!window.__xrobAppReady) {
      const where = event.filename ? ` (${event.filename.split('/').pop()}:${event.lineno || 0})` : '';
      show(`Dashboard JavaScript error: ${event.message || 'unknown error'}${where}`);
    }
  });
  window.addEventListener('unhandledrejection', (event) => {
    if (!window.__xrobAppReady) show(`Dashboard startup failed: ${event.reason?.message || event.reason || 'unhandled promise rejection'}`);
  });
})();
