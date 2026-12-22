(() => {
  const workbench = '/hub/workbench/';
  let request;
  function current() {
    if (request) return request;
    const header = document.getElementById('hub-page-header');
    if (header?.dataset.account) {
      request = Promise.resolve(JSON.parse(header.dataset.account));
      return request;
    }
    const endpoint = header?.dataset.hubArea === 'console' ? '/hub/ui-account' : '/hub/whoami';
    request = fetch(endpoint, { credentials: 'same-origin', cache: 'no-store', signal: AbortSignal.timeout?.(8000) })
      .then(response => response.ok ? response.json() : {})
      .catch(() => ({}));
    return request;
  }
  async function updateNavigation(navigation, fixedDisplay) {
    if (!Array.isArray(navigation)) return;
    const user = await current();
    const fixed = fixedDisplay ?? user.fixed_display;
    if (!user.email || (JSON.stringify(user.navigation) === JSON.stringify(navigation) &&
        JSON.stringify(user.fixed_display) === JSON.stringify(fixed))) return;
    const updated = { ...user, navigation, fixed_display:fixed };
    request = Promise.resolve(updated);
    window.dispatchEvent(new CustomEvent('hub:account', { detail: updated }));
  }
  function avatarUrl(user) {
    if (typeof user.avatar_url !== 'string') return '';
    try {
      const link = new URL(user.avatar_url);
      if (link.protocol === 'https:' && !link.username && !link.password) return link.href;
    } catch { /* The name initial is used when the URL is invalid. */ }
    return '';
  }
  function routes(user, mainOrigin = '') {
    const origin = user?.workbench_origin;
    const home = origin ? origin + workbench : mainOrigin + '/';
    return { home, apps: home + '#apps', software: home + 'software/',
      guide: origin ? home + 'guide' : mainOrigin + '/hub/guide',
      health: origin === location.origin ? workbench + 'health' : '/hub/health',
      logout: origin === location.origin ? '/hub/logout?all=1' : '/hub/logout' };
  }
  window.HubAccount = { current, updateNavigation, avatarUrl, routes, workbench };
  if (document.getElementById('hub-page-header')) current();
})();
