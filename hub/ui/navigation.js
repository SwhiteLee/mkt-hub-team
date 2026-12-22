(() => {
  const workbench = HubAccount.workbench;
  const pages = new Map([
    ['/', 'portal'], ['/index.html', 'portal'], ['/software/', 'software'], ['/software', 'software'],
    ['/hub/guide', 'guide'], ['/hub/me', 'me'], ['/hub/me/', 'me'],
    ['/admin/', 'admin'], ['/admin', 'admin'], ['/admin/appearance', 'appearance'],
    ['/admin/notices', 'notices'], ['/log/', 'log'], ['/log', 'log'],
    [workbench, 'portal'], [workbench + 'software/', 'software'], [workbench + 'guide', 'guide'],
  ]);
  const workbenchDestinations = { portal: workbench, software: workbench + 'software/', guide: workbench + 'guide' };
  const consolePages = new Set(['admin', 'log', 'notices']);
  const viewType = 'application/vnd.mkt-hub.view+json';
  const initializers = new Map();
  const loading = new Map();
  const header = () => document.getElementById('hub-page-header');
  const main = () => document.querySelector('main');
  const shell = () => main()?.closest('.console-shell');
  const address = url => url.origin + url.pathname + url.search;
  const isPortalView = url => pages.get(url.pathname) === 'portal' && ['', '#home', '#apps'].includes(url.hash);
  const extras = '[data-hub-page-sidecar]';
  const styles = 'style[data-hub-page-style]';
  let rendered = new URL(location.href);
  let index = history.state?.hubIndex ?? 0;
  let restoring = false;
  let active;
  let request;
  let beforeLeave;

  function register(page, initialize) {
    initializers.set(page, initialize);
  }

  function load(page) {
    if (page === 'portal' || initializers.has(page)) return Promise.resolve();
    if (!loading.has(page)) loading.set(page, new Promise((resolve, reject) => {
      const script = document.createElement('script');
      script.src = '/hub/ui/' + page + '-page.js';
      script.onload = () => initializers.has(page) ? resolve() : reject(new Error('View unavailable'));
      script.onerror = () => { script.remove(); reject(new Error('View unavailable')); };
      document.head.append(script);
    }).catch(error => { loading.delete(page); throw error; }));
    return loading.get(page);
  }

  function mount(page) {
    active = new AbortController();
    const { signal } = active;
    const body = main();
    const sidecars = [...document.body.querySelectorAll(extras)];
    const query = selector => body?.querySelector(selector) || sidecars.find(node => node.matches(selector)) ||
      sidecars.map(node => node.querySelector(selector)).find(Boolean) || null;
    const guardLeave = guard => {
      if (signal.aborted) return;
      beforeLeave = guard;
      return () => { if (beforeLeave === guard) beforeLeave = undefined; };
    };
    initializers.get(page)?.({ main: body, query, signal, guardLeave });
    HubPublicPages.mount();
  }

  function recordScroll(destination) {
    const card = destination && [...main().querySelectorAll('.hub-catalog-card')].find(link => link.href === destination.href);
    history.replaceState({ ...history.state, hubIndex: index, hubScroll: main().scrollTop, hubCard: card?.href,
      hubFilters: HubPublicPages.filters() }, '');
  }

  function push(url) {
    const fromList = history.state?.hubCard === url.href && pages.get(url.pathname) === 'software' &&
      url.pathname === location.pathname && url.searchParams.has('app') && !location.search;
    history.pushState({ hubIndex: ++index, hubScroll: 0, fromList }, '', url);
  }

  function useHistoryEntry(state) {
    index = state?.hubIndex ?? index;
  }

  function restoreHistory(state) {
    if (Number.isInteger(state?.hubIndex) && state.hubIndex !== index) {
      restoring = true;
      history.go(index - state.hubIndex);
    } else {
      history.replaceState({ hubIndex: index, hubScroll: main().scrollTop }, '', rendered);
    }
  }

  function showPortalView(url, savedScroll) {
    rendered = url;
    window.dispatchEvent(new Event('hub:view'));
    main().scrollTop = savedScroll;
  }

  function parseView(view) {
    const doc = new DOMParser().parseFromString(
      '<!doctype html><head>' + view.styles + '</head><body>' + view.main + view.sidebar + view.sidecars + '</body>',
      'text/html'
    );
    const content = doc.querySelector('main');
    if (!content || (consolePages.has(view.page) && !shell() && !doc.querySelector('.console-sider'))) {
      throw new Error('View unavailable');
    }
    return { ...view, doc };
  }

  function portalView(html) {
    const doc = new DOMParser().parseFromString(html, 'text/html');
    if (doc.body.dataset.hubPage !== 'portal' || !doc.querySelector('main')) throw new Error('View unavailable');
    return { doc, page: 'portal', title: doc.title, bodyClass: doc.body.className };
  }

  function update(view, url, clicked) {
    const { doc, page } = view;
    const focus = main();
    const workspace = shell();
    const consolePage = consolePages.has(page);
    const incoming = document.importNode(doc.querySelector('main'), true);
    const extraNodes = [...doc.body.querySelectorAll(extras)].map(node => document.importNode(node, true));
    const styleNodes = [...doc.head.querySelectorAll(styles)].map(node => document.importNode(node, true));
    const savedScroll = clicked ? 0 : history.state?.hubScroll ?? 0;
    if (clicked) recordScroll(url);
    else useHistoryEntry(history.state);

    active?.abort();
    beforeLeave = undefined;
    for (const node of [focus, ...document.body.querySelectorAll(extras)]) {
      HubComponents.unmountWithin(node);
      if (node !== focus) node.remove();
    }
    for (const node of document.head.querySelectorAll(styles)) node.remove();
    document.head.prepend(...styleNodes);
    if (consolePage && !workspace) {
      const next = document.createElement('div');
      next.className = 'console-shell';
      next.append(document.importNode(doc.querySelector('.console-sider'), true), incoming);
      focus.replaceWith(next);
    } else if (!consolePage && workspace) {
      HubComponents.unmountWithin(workspace.querySelector('.console-sider'));
      workspace.replaceWith(incoming);
    } else {
      focus.replaceWith(incoming);
    }
    document.body.append(...extraNodes);
    header().dataset.hubArea = consolePage ? 'console' : 'public';
    document.body.className = view.bodyClass;
    document.body.dataset.hubPage = page;
    HubAccount.updateNavigation(view.profile?.navigation, view.profile?.fixed_display);
    rendered = url;
    if (clicked) push(url);
    document.title = view.title;
    HubUI.mountPublicBody(incoming);
    incoming.scrollTop = savedScroll;
    window.dispatchEvent(new Event('hub:view'));
    incoming.tabIndex = -1;
    incoming.focus({ preventScroll: true });
    mount(page);
    if (!clicked) incoming.scrollTop = savedScroll;
    const anchor = url.hash && document.getElementById(url.hash.slice(1));
    if (clicked && anchor && !anchor.closest('[data-console-module], .hub-catalog')) anchor.scrollIntoView();
  }

  async function visit(url, clicked) {
    request?.abort();
    const controller = new AbortController();
    request = controller;
    const { signal } = controller;
    try {
      const response = await fetch(url, { credentials: 'same-origin', cache: 'no-store', redirect: 'error', signal,
        headers: { Accept: viewType, 'X-Hub-Shell': shell() ? 'console' : 'public' } });
      if (!response.ok) throw new Error('View unavailable');
      const page = pages.get(url.pathname);
      const type = response.headers.get('Content-Type') || '';
      let view;
      if (page === 'portal' && type.startsWith('text/html')) {
        view = portalView(await response.text());
      } else {
        if (!type.startsWith(viewType)) throw new Error('View unavailable');
        const payload = await response.json();
        const profile = await HubAccount.current();
        const fields = ['email', 'role', 'owner', 'super_admin', 'management_origin', 'workbench_origin'];
        if (payload.page !== page || !payload.profile ||
            fields.some(key => (payload.profile[key] || '') !== (profile[key] || ''))) {
          throw new Error('View unavailable');
        }
        view = parseView(payload);
      }
      await load(page);
      if (signal.aborted) return;
      if (beforeLeave?.() === false) {
        if (!clicked) restoreHistory(history.state);
        return;
      }
      update(view, url, clicked);
    } catch {
      if (signal.aborted) return;
      if (!clicked && beforeLeave?.() === false) restoreHistory(history.state);
      else if (clicked) location.assign(url.href);
      else location.reload();
    } finally {
      if (request === controller) request = null;
    }
  }

  window.HubNavigation = { register };
  document.addEventListener('DOMContentLoaded', () => {
    const page = document.body.dataset.hubPage;
    mount(page);
    if (!header() || !main() || page !== pages.get(location.pathname)) return;
    // A page from an older deployment may not have the shared shell's script policy.
    const secured = Boolean(document.querySelector('meta[http-equiv="Content-Security-Policy"]'));
    const canVisit = url => secured && url.origin === location.origin && pages.has(url.pathname);
    if (workbenchDestinations[page] && !location.pathname.startsWith(workbench)) {
      HubAccount.current().then(profile => {
        if (!profile.workbench_origin || profile.workbench_origin === location.origin) return;
        const current = new URL(location.href);
        const currentPage = pages.get(current.pathname);
        const destination = workbenchDestinations[currentPage];
        // SimPlay's existing download queue uses the public origin's login.
        if (!destination || (currentPage === 'software' && current.searchParams.get('app') === 'simplay' &&
            current.searchParams.get('download') === '1')) return;
        current.searchParams.set('hub-theme', HubTheme.current().mode);
        const next = destination + current.search + current.hash;
        location.replace('/hub/admin-ticket?next=' + encodeURIComponent(next));
      });
    }
    history.scrollRestoration = 'manual';
    recordScroll();
    document.addEventListener('click', event => {
      if (event.defaultPrevented || event.button !== 0 || event.altKey || event.ctrlKey || event.metaKey || event.shiftKey) return;
      const link = event.target.closest?.('a[href]');
      if (!link || (link.target && link.target !== '_self') || link.hasAttribute('download')) return;
      const url = new URL(link.href);
      if (link.matches('.hub-software-back') && history.state?.fromList && url.origin === location.origin &&
          url.pathname === location.pathname) {
        event.preventDefault();
        history.back();
        return;
      }
      if (address(url) === address(rendered)) {
        request?.abort();
        if (url.href === rendered.href) {
          if (!url.hash || isPortalView(url)) {
            event.preventDefault();
            main().scrollTop = 0;
          }
          return;
        }
        event.preventDefault();
        recordScroll();
        const previous = rendered;
        push(url);
        if (isPortalView(url)) showPortalView(url, 0);
        else {
          rendered = url;
          window.dispatchEvent(new HashChangeEvent('hashchange', { oldURL: previous.href, newURL: url.href }));
          const target = document.getElementById(url.hash.slice(1));
          if (target && !target.closest('[data-console-module]')) target.scrollIntoView();
        }
      } else if (canVisit(url)) {
        event.preventDefault();
        visit(url, true);
      }
    }, { capture: true });
    window.addEventListener('hashchange', () => {
      if (location.href === rendered.href || address(new URL(location.href)) !== address(rendered)) return;
      rendered = new URL(location.href);
      if (!Number.isInteger(history.state?.hubIndex)) index++;
      recordScroll();
    });
    window.addEventListener('popstate', event => {
      if (restoring) { restoring = false; return; }
      const url = new URL(location.href);
      if (address(url) === address(rendered)) {
        request?.abort();
        if (Number.isInteger(event.state?.hubIndex)) useHistoryEntry(event.state);
        if (isPortalView(url) && url.href !== rendered.href) showPortalView(url, event.state?.hubScroll ?? 0);
        return;
      }
      if (canVisit(url)) visit(url, false);
      else location.reload();
    });
  }, { once: true });
})();
