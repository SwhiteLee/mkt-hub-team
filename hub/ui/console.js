(() => {
  const { createElement: h } = React;
  const { Tabs } = antd;
  const { mount } = HubComponents;
  const icons = {
    's-wait': 'Audit', 's-draft': 'Experiment', 's-live': 'Appstore',
    's-login': 'Team', 's-share': 'FolderOpen', 's-dir': 'Contacts', notices: 'Bell',
    's-server': 'CloudServer', log: 'FileSearch', 's-more': 'Link',
  };
  let nextAnchor;
  let source;
  let available;
  let active;
  let modules;
  let peopleTabs;
  let people;
  const menuSize = new ResizeObserver(revealActiveLink);

  function readBody() {
    const sidebar = document.querySelector('.console-sider');
    if (sidebar !== source) {
      source = sidebar;
      const links = [...(sidebar?.querySelectorAll('[data-console-key]') || [])];
      for (const link of links) {
        if (link.firstElementChild?.classList.contains('console-link-icon')) continue;
        const glyph = document.createElement('span');
        glyph.className = 'console-link-icon';
        glyph.setAttribute('aria-hidden', 'true');
        link.prepend(glyph);
        mount(glyph, HubIcon(icons[link.dataset.consoleKey]));
      }
      available = new Map(links.map(link => [link.dataset.consoleKey, link]));
      menuSize.disconnect();
      if (sidebar) {
        menuSize.observe(sidebar);
        const menu = sidebar.querySelector('.console-menu');
        if (menu) menuSize.observe(menu);
      }
    }
    modules = [...document.querySelectorAll('.console-shell > main [data-console-module]')];
    peopleTabs = document.getElementById('people-tabs');
    people = [...(peopleTabs?.querySelectorAll('[data-people-key]') || [])].map(link => ({
      key: link.dataset.peopleKey, label: link.textContent,
    }));
    if (!modules.length) active = document.body.dataset.hubPage || active;
    nextAnchor = undefined;
  }

  function showModule(scroll) {
    if (!source) return;
    const key = location.hash.slice(1);
    const target = document.getElementById(key);
    const section = target?.closest('[data-console-module]') ||
      modules.find(module => module.dataset.anchorPrefix && key.startsWith(module.dataset.anchorPrefix)) || modules[0];
    if (section) {
      const moduleKey = section.dataset.consoleModule;
      const parentKey = section.dataset.consoleParent;
      for (const module of modules) module.hidden = module !== section;
      if (peopleTabs) {
        peopleTabs.hidden = !parentKey;
        if (parentKey) mount(peopleTabs, h(Tabs, { activeKey: moduleKey,
          items: people.map(tab => ({ ...tab, label: h('a', { href: '#' + tab.key, 'data-people-key': tab.key }, tab.label) })),
          onChange: value => { location.hash = value; } }));
      }
      active = parentKey || moduleKey;
      const item = available.get(active);
      if (item) document.title = item.textContent + ' · 管理员控制台';
      if (scroll || nextAnchor === key) {
        if (target && key !== moduleKey) {
          target.scrollIntoView({ block: 'start' });
          nextAnchor = undefined;
        } else {
          if (scroll) document.querySelector('.console-shell > main').scrollTop = 0;
          nextAnchor = target ? undefined : key;
        }
      }
    }
    for (const [key, link] of available) {
      if (key === active) link.setAttribute('aria-current', 'page');
      else link.removeAttribute('aria-current');
    }
    revealActiveLink();
  }

  const narrow = matchMedia('(max-width: 680px)');
  function revealActiveLink() {
    if (!narrow.matches || !source?.isConnected) return;
    const link = available.get(active)?.getBoundingClientRect();
    if (!link?.width) return;
    const view = source.getBoundingClientRect();
    source.scrollLeft += (link.left + link.right - view.left - view.right) / 2;
  }

  let renderedPage = location.pathname + location.search;
  window.addEventListener('hashchange', () => {
    if (renderedPage === location.pathname + location.search) showModule(true);
  });
  document.addEventListener('hub:console-content', () => showModule(false));
  window.addEventListener('hub:view', () => {
    renderedPage = location.pathname + location.search;
    readBody();
    showModule(Boolean(location.hash));
  });
  readBody();
  showModule(Boolean(location.hash));
})();
