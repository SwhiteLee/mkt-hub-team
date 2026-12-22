(() => {
  const root = document.documentElement;
  const pendingPaint = new Set();
  const paintDone = new AbortController();
  let showingPreviousPage = false;
  let parsed = false;
  let deadline;

  function reveal() {
    root.classList.remove('hub-ui-starting');
    showingPreviousPage = false;
    pendingPaint.clear();
    paintDone.abort();
    clearTimeout(deadline);
  }

  function revealWhenReady() {
    if (showingPreviousPage && parsed && !pendingPaint.size) {
      setTimeout(() => { if (showingPreviousPage && !pendingPaint.size) reveal(); }, 0);
    }
  }

  function holdFirstPaint(promise) {
    if (!showingPreviousPage) return;
    pendingPaint.add(promise);
    const settled = () => {
      pendingPaint.delete(promise);
      revealWhenReady();
    };
    Promise.resolve(promise).then(settled, settled);
  }

  function waitForFirstPaint(target, ready) {
    if (!showingPreviousPage) return;
    holdFirstPaint(new Promise(resolve => {
      function finish() {
        watcher.disconnect();
        paintDone.signal.removeEventListener('abort', finish);
        resolve();
      }
      function check() {
        if (ready()) finish();
      }
      const watcher = new MutationObserver(check);
      watcher.observe(target, { subtree: true, childList: true, attributes: true });
      paintDone.signal.addEventListener('abort', finish, { once: true });
      check();
    }));
  }

  if (document.readyState === 'loading') {
    root.classList.add('hub-ui-starting');
    showingPreviousPage = document.referrer.startsWith(location.origin + '/') &&
      'onpagereveal' in window && CSS.supports('selector(:active-view-transition)');
    if (showingPreviousPage) {
      deadline = setTimeout(reveal, 2000);
      window.addEventListener('pagereveal', event => {
        if (event.viewTransition) return;
        showingPreviousPage = false;
        if (parsed) requestAnimationFrame(reveal);
      }, { once: true });
    }
    window.addEventListener('DOMContentLoaded', () => {
      parsed = true;
      if (showingPreviousPage) revealWhenReady();
      else requestAnimationFrame(reveal);
    }, { once: true });
  }

  const key = 'mkt-hub-appearance';
  const workbenchKey = 'mkt-hub-workbench-theme-set';
  const system = matchMedia('(prefers-color-scheme: dark)');
  const choices = ['light', 'dark', 'system'];
  let mode = 'system';
  try {
    const saved = localStorage.getItem(key);
    if (choices.includes(saved)) mode = saved;
  } catch { /* The preference is optional. */ }
  const url = new URL(location.href);
  if (url.pathname.startsWith('/hub/workbench/') && url.searchParams.has('hub-theme')) {
    const incoming = url.searchParams.get('hub-theme');
    try {
      if (choices.includes(incoming) && !localStorage.getItem(workbenchKey)) {
        mode = incoming;
        localStorage.setItem(key, mode);
        localStorage.setItem(workbenchKey, '1');
      }
    } catch { if (choices.includes(incoming)) mode = incoming; }
    url.searchParams.delete('hub-theme');
    history.replaceState(history.state, '', url);
  }

  let snapshot;
  let finishSwitch;
  function current() { return snapshot; }

  function subscribe(listener) {
    window.addEventListener('hub-theme', listener);
    return () => window.removeEventListener('hub-theme', listener);
  }

  function apply() {
    const dark = mode === 'dark' || (mode === 'system' && system.matches);
    if (snapshot?.mode === mode && snapshot.dark === dark) return;
    const changingColors = snapshot && snapshot.dark !== dark;
    const commit = () => {
      snapshot = { mode, dark };
      root.dataset.theme = dark ? 'dark' : 'light';
      window.dispatchEvent(new Event('hub-theme'));
    };

    if (changingColors) root.classList.add('hub-theme-switching');
    // React roots and the document must switch their theme before the browser can paint either one.
    if (snapshot && window.ReactDOM?.flushSync) window.ReactDOM.flushSync(commit);
    else commit();

    if (changingColors) {
      cancelAnimationFrame(finishSwitch);
      finishSwitch = requestAnimationFrame(() => {
        finishSwitch = requestAnimationFrame(() => root.classList.remove('hub-theme-switching'));
      });
    }
  }
  function set(value) {
    if (!choices.includes(value)) return;
    mode = value;
    try {
      localStorage.setItem(key, mode);
      localStorage.setItem(workbenchKey, '1');
    } catch { /* The current page can still switch. */ }
    apply();
  }
  system.addEventListener('change', apply);
  apply();
  window.HubTheme = { current, subscribe, set, holdFirstPaint, waitForFirstPaint };
})();
