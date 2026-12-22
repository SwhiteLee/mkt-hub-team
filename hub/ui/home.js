(() => {
  const { createElement: h, useEffect, useLayoutEffect, useRef, useState } = React;
  const appearance = window.HubAppearance;
  const { Provider, useAppearance, useTheme } = HubComponents;
  const pages = [
    { key: 'home', label: '首页', title: 'BOLE MARKETING HUB', subtitle: '博乐市场中枢' },
    { key: 'apps', label: '应用集', title: '应用集', subtitle: '浏览市场部常用的应用和工具。' },
    { key: 'software', label: '软件下载', title: '软件下载', subtitle: '选择软件，查看适用系统、安装包和说明。' },
  ];

  let slotRenderer;
  function loadSlotRenderer() {
    if (slotRenderer) return slotRenderer;
    const load = name => new Promise((resolve, reject) => {
      const script = document.createElement('script');
      script.src = '/hub/ui/' + name;
      script.onload = resolve;
      script.onerror = () => { script.remove(); reject(new Error(name)); };
      document.head.append(script);
    });
    slotRenderer = (window.HubJackpotModel ? Promise.resolve() : load('jackpot-model.js'))
      .then(() => window.HubSlotMachine || load('slot-machine.js').then(() => window.HubSlotMachine))
      .catch(() => { slotRenderer = null; return null; });
    return slotRenderer;
  }

  function Slot({ preview }) {
    const host = useRef(null);
    const effects = useRef(null);
    useEffect(() => {
      const target = host.current;
      const effectCanvas = effects.current;
      let disposed = false;
      let cleanup;
      let attached = false;
      let pendingSpin = false;
      const listener = new AbortController();
      const attach = async () => {
        const renderer = await loadSlotRenderer();
        if (!renderer || disposed || attached) return;
        attached = true;
        cleanup = preview ? renderer.attachPreview(target) : renderer.attachMachine(target, effectCanvas);
        if (pendingSpin) target.click();
      };
      let observer;
      let frame;
      if (preview) {
        observer = new IntersectionObserver(entries => {
          if (!entries.some(entry => entry.isIntersecting)) return;
          observer.disconnect();
          attach();
        }, { rootMargin: '160px' });
        observer.observe(target);
      } else {
        target.addEventListener('click', () => {
          if (attached) return;
          pendingSpin = true;
          attach();
        }, { signal: listener.signal });
        frame = requestAnimationFrame(() => { frame = requestAnimationFrame(attach); });
      }
      return () => {
        disposed = true;
        listener.abort();
        observer?.disconnect();
        cancelAnimationFrame(frame);
        cleanup?.();
      };
    }, [preview]);
    return h(React.Fragment, null,
      h('button', { ref: host, type: 'button', className: 'hero-slot', disabled: preview,
        'aria-label': preview ? '老虎机预览' : '老虎机，点击转动，拖动或用方向键调整角度',
        'aria-busy': preview ? undefined : 'false' },
      h('img', { className: 'slot-poster', src: '/hub/ui/slot-poster.webp', alt: '', width: 875, height: 572,
        loading: preview ? 'lazy' : undefined, fetchpriority: preview ? undefined : 'high' }),
      h('span', { className: 'slot-fallback', hidden: true, 'aria-hidden': 'true' },
        h('span', { className: 'slot-fallback-reels' }, ...[0, 1, 2].map(index =>
          h('canvas', { key: index, width: 106, height: 162 }))),
        h('span', { className: 'slot-fallback-lever' }))),
      !preview && h('canvas', { className: 'slot-effects', ref: effects, 'aria-hidden': 'true' }));
  }

  function applyColors(settings, dark) {
    const accent = appearance.palette(settings.accent, dark);
    const defaultAccent = settings.accent === appearance.defaults.accent;
    for (const [key, value] of Object.entries({
        focus: defaultAccent && dark ? '#69b1ff' : accent.accent,
        'accent-ink': accent.onAccent, 'accent-hover': accent.hover,
        'brand-fill': defaultAccent ? '#0958d9' : accent.accent,
        'hub-primary-bg': defaultAccent ? '#0958d9' : accent.accent,
        'hub-primary-ink': defaultAccent ? '#fff' : accent.onAccent,
        link: defaultAccent ? (dark ? '#91caff' : '#0958d9') : accent.ink,
        selected: defaultAccent ? (dark ? '#112545' : '#e6f4ff') : accent.soft,
    })) document.documentElement.style.setProperty('--' + key, value);
  }

  function useColors(settings, dark) {
    useLayoutEffect(() => applyColors(settings, dark), [settings, dark]);
  }

  function Heading({ item, settings, className = '', catalog = false }) {
    const page = appearance.pageSettings(item, settings);
    const font = appearance.usePageFont(page.font);
    const text = [h('h1', { key: 'title' }, appearance.renderText(page, 'title', font)),
      (!catalog || page.subtitle !== item.subtitle || page.subtitleRuns) &&
        h('p', { key: 'subtitle' }, appearance.renderText(page, 'subtitle', font))];
    return h('section', { className: 'public-hero ' + className + (catalog ? ' hub-public-heading' : '') }, text);
  }

  function Landing({ settings, dark, preview = false, routes = HubAccount.routes() }) {
    const background = appearance.useHomeBackground(settings, dark);
    const { lightBacklightColor, darkBacklightColor, backlightOpacity, glowColor } = appearance.homeBackground(settings);
    const backlight = dark ? darkBacklightColor : lightBacklightColor;
    return h('section', { className: 'landing-content', 'aria-label': '首页',
      'data-backlight': backlight ? '' : undefined,
      style: { '--landing-back-light': backlight || undefined, '--landing-bottom-light': glowColor || undefined,
        '--landing-back-opacity': backlightOpacity == null ? undefined : backlightOpacity + '%' } },
    background,
    h('div', { className: 'landing-stack' },
      h(Heading, { item: pages[0], settings, className: 'landing-title page-inner' }),
      h(Slot, { preview }),
      h('nav', { className: 'landing-actions', 'aria-label': '首页入口', inert: preview ? '' : undefined },
        h('a', { href: routes.apps, className: 'landing-action landing-action-primary' }, HubIcon('Appstore'), '打开应用集'),
        h('a', { href: routes.software, className: 'landing-action' }, HubIcon('Download'), '软件下载'))));
  }

  function AccountAvatar({ user }) {
    const source = HubAccount.avatarUrl(user);
    const [loaded, setLoaded] = useState('');
    const [failed, setFailed] = useState('');
    const name = user.name || user.email;
    const hasImage = source && source !== failed;
    return h('span', { className: 'hub-avatar', 'data-loading': hasImage && loaded !== source ? '' : undefined },
      h('span', { className: 'hub-employee-avatar', 'aria-hidden': 'true' },
        hasImage ? h('img', { src: source, alt: '', referrerPolicy: 'no-referrer',
          onLoad: () => setLoaded(source), onError: () => setFailed(source) }) : name ? Array.from(name)[0] : HubIcon('User')));
  }

  function HeaderBrand({ href, logo, pending }) {
    const [loaded, setLoaded] = useState('');
    const [failed, setFailed] = useState('');
    useLayoutEffect(() => { setFailed(''); }, [logo]);
    const shown = (logo || pending) ? loaded : '';
    const loading = logo && logo !== shown && logo !== failed;
    const name = '博乐市场中枢';
    const images = [
      shown && h('img', { key: shown, src: shown, alt: '' }),
      loading && h('img', { key: logo, src: logo, alt: '', hidden: Boolean(shown), 'data-loading': '',
        onLoad: () => setLoaded(logo), onError: () => setFailed(logo) }),
    ];
    return h('a', { href, className: 'hub-main-brand', 'aria-label': name, 'data-loading': pending && !shown ? '' : undefined },
      pending || shown || loading ? images : h(React.Fragment, null,
        h('span', { className: 'hub-brand-mark', 'aria-hidden': 'true' }, ...[0, 1, 2, 3].map(key => h('i', { key }))),
        h('span', { className: 'hub-main-brand-name' }, name)));
  }

  function MainNavigation({ routes, page, apps = [] }) {
    const nav = useRef(null);
    const more = useRef(null);
    const widths = useRef(null);
    const [count, setCount] = useState(0);
    const hasMore = count < apps.length;
    useLayoutEffect(() => {
      if (!apps.length) return;
      const row = nav.current;
      const bar = row.parentElement;
      // 两边预留相同空间。量实际文字宽度，英文、中文和长项目名都按可用宽度折叠。
      const fit = () => {
        const style = getComputedStyle(bar);
        const side = parseFloat(style.paddingLeft) + parseFloat(style.columnGap) +
          parseFloat(style.getPropertyValue('--nav-side'));
        const gap = parseFloat(getComputedStyle(row).columnGap);
        const sizes = [...widths.current.children].map(node => node.offsetWidth + gap);
        const trigger = sizes.pop();
        const available = bar.clientWidth - 2 * side - row.children[0].offsetWidth - row.children[1].offsetWidth - gap;
        let used = sizes.reduce((sum, width) => sum + width, 0);
        if (used > available) {
          while (sizes.length && used + trigger > available) used -= sizes.pop();
        }
        setCount(sizes.length);
      };
      fit();
      const observer = new ResizeObserver(fit);
      observer.observe(bar);
      for (const item of widths.current.children) observer.observe(item);
      return () => observer.disconnect();
    }, [apps, page]);
    useLayoutEffect(() => {
      if (!more.current) return;
      const menu = more.current;
      menu.open = false;
      const close = event => { if (!menu.contains(event.target)) menu.open = false; };
      document.addEventListener('pointerdown', close);
      return () => document.removeEventListener('pointerdown', close);
    }, [hasMore, page]);
    const link = app => h('a', { key: app.url, href: app.url, title: app.name }, app.name);
    const label = h('span', { className: 'hub-more-label' }, '更多');
    return h('nav', { ref: nav, className: 'hub-main-nav', 'aria-label': '网站导航' },
      h('a', { href: routes.apps, 'aria-current': page === 'apps' ? 'page' : undefined }, '应用集'),
      h('a', { href: routes.software, 'aria-current': page === 'software' ? 'page' : undefined }, '软件下载'),
      ...apps.slice(0, count).map(link),
      hasMore && h('details', { key: 'more', ref: more, className: 'hub-nav-more',
        onKeyDown: e => {
          if (e.key === 'Escape' && more.current.open) {
            more.current.open = false;
            more.current.querySelector('summary').focus();
          }
        },
        onBlur: e => { if (!e.currentTarget.contains(e.relatedTarget)) e.currentTarget.open = false; },
      }, h('summary', null, label), h('div', { className: 'hub-nav-list' }, ...apps.slice(count).map(link))),
      apps.length > 0 && h('span', { key: 'widths', ref: widths, className: 'hub-nav-widths', 'aria-hidden': true },
        ...apps.map(app => h('span', { key: app.url }, app.name)), label));
  }

  function Header({ settings, theme, user: account, page = 'home', preview = false,
    mainOrigin = '', appearanceReady = true }) {
    const user = account || {};
    const branding = appearance.useHeaderBranding(settings, theme.dark);
    const menu = useRef(null);
    const trigger = useRef(null);
    const isAdmin = user.role === 'admin';
    const managementOrigin = user.management_origin || '';
    const routes = HubAccount.routes(user, mainOrigin);
    const currentPath = location.pathname + location.search + location.hash;
    const next = location.pathname === '/hub/login/start' ? new URLSearchParams(location.search).get('next') || '/' : currentPath;
    const signIn = mainOrigin + '/hub/login/start?next=' + encodeURIComponent(next);
    const roleLabels = { admin: user.super_admin ? '超级管理员' : '普通管理员', developer: '开发者', visitor: '访客' };
    useEffect(() => {
      if (preview) return undefined;
      const close = event => { if (menu.current && !menu.current.contains(event.target)) menu.current.open = false; };
      document.addEventListener('pointerdown', close);
      return () => document.removeEventListener('pointerdown', close);
    }, [preview]);
    const closeMenu = () => {
      if (menu.current) menu.current.open = false;
      trigger.current?.focus();
    };
    const accountLink = (key, href, label, icon) => h('a', {
      href, onClick: closeMenu, 'aria-current': page === key ? 'page' : undefined,
    }, HubIcon(icon), label);
    const options = [['system', '跟随系统'], ['light', '明亮模式'], ['dark', '黑暗模式']];
    const actions = !account ? h('span', { className: 'hub-avatar-spacer', 'aria-hidden': 'true' }) :
      h('details', { ref: menu, className: 'hub-account-details', onKeyDown: event => {
        if (event.key === 'Escape' && menu.current?.open) { event.stopPropagation(); closeMenu(); }
      } },
      h('summary', { ref: trigger, className: 'hub-account-menu', 'aria-label': '账号菜单' }, h(AccountAvatar, { user })),
      h('div', { className: 'hub-account-popover' },
        user.email && h('div', { className: 'hub-account-name' },
          h(AccountAvatar, { user }),
          h('div', { className: 'hub-account-identity' },
            h('strong', null, user.name || user.email), h('small', null, user.email),
            h('small', null, user.owner ? '站负责人' : roleLabels[user.role]))),
        canPublish(user) && h('nav', { className: 'hub-account-links', 'aria-label': '账号快捷入口' },
          isAdmin && accountLink('admin', managementOrigin + '/admin/', '管理员控制台', 'Appstore'),
          isAdmin && accountLink('appearance', managementOrigin + '/admin/appearance', '外观设置', 'BgColors'),
          accountLink('me', managementOrigin + '/hub/me', '我的发布', 'Rocket')),
        h('fieldset', { className: 'hub-theme-options' }, h('legend', null, '主题'),
          ...options.map(([key, label]) => h('label', { className: 'hub-theme-option', key },
            h('input', { className: 'hub-visually-hidden', type: 'radio', name: 'hub-theme-' + (preview ? 'preview' : 'header'),
              value: key, checked: theme.mode === key, onChange: () => { HubTheme.set(key); closeMenu(); } }),
            h('span', null, label), h('span', { className: 'hub-theme-check', 'aria-hidden': 'true' }, HubIcon('Check'))))),
        h('a', { className: 'hub-account-session', href: user.email ? routes.logout : signIn }, user.email ? '退出登录' : '登录')));
    return h('header', { className: 'hub-main-header', 'data-hub-header-ready': '',
      style: branding.style, inert: preview ? '' : undefined },
      branding.backgroundLayers,
      h('div', { className: 'hub-main-bar' },
        h(HeaderBrand, { href: routes.home, logo: branding.logo, pending: !appearanceReady || branding.logoPending }),
        h(MainNavigation, { routes, page, apps: user.navigation }),
        h('div', { className: 'hub-header-actions' }, actions)));
  }

  window.HubUI = { pages, Heading, Landing, Header, useAccount, useTheme, useColors, applyColors };
  const headerRoot = document.getElementById('hub-page-header');

  function updateView() {
    const page = document.body.dataset.hubPage;
    const view = page === 'portal' ? (location.hash === '#apps' ? 'apps' : 'home') : (page ?? headerRoot?.dataset.page ?? '');
    document.body.dataset.hubView = view;
    return view;
  }

  function SiteHeader() {
    const { mode: theme, appearance: settings, appearanceReady } = useAppearance();
    const user = useAccount();
    const [view, setView] = useState(updateView);
    useColors(settings, theme.dark);
    appearance.useTabIcon(settings.favicon);
    useEffect(() => {
      const route = () => setView(updateView());
      window.addEventListener('hashchange', route);
      window.addEventListener('hub:view', route);
      return () => {
        window.removeEventListener('hashchange', route);
        window.removeEventListener('hub:view', route);
      };
    }, []);
    return h(Provider, { mode: theme, appearance: settings },
      h(Header, { settings, user, theme, page: view, appearanceReady, mainOrigin: headerRoot.dataset.mainOrigin || '' }));
  }

  function LandingView() {
    const { mode, appearance: settings } = useAppearance();
    const user = useAccount();
    const [view, setView] = useState(updateView);
    useEffect(() => {
      const changed = () => setView(updateView());
      window.addEventListener('hashchange', changed);
      window.addEventListener('hub:view', changed);
      return () => {
        window.removeEventListener('hashchange', changed);
        window.removeEventListener('hub:view', changed);
      };
    }, []);
    return view === 'home' && h(Landing, { settings, dark: mode.dark,
      routes: HubAccount.routes(user, headerRoot?.dataset.mainOrigin) });
  }

  function canPublish(user) {
    return user?.role === 'admin' || user?.role === 'developer';
  }

  function useAccount() {
    const [user, setUser] = useState(null);
    useEffect(() => {
      const update = event => setUser(event.detail);
      HubAccount.current().then(setUser);
      window.addEventListener('hub:account', update);
      return () => window.removeEventListener('hub:account', update);
    }, []);
    return user;
  }

  function mountPublicBody(main) {
    updateView();
    const homeRoot = main?.querySelector('#hub-home');
    if (homeRoot) HubComponents.mount(homeRoot, h(LandingView), true);
  }

  window.HubUI.mountPublicBody = mountPublicBody;
  if (headerRoot) {
    HubTheme.waitForFirstPaint(headerRoot, () =>
      headerRoot.querySelector('[data-hub-header-ready]') && !headerRoot.querySelector('[data-loading], .hub-avatar-spacer'));
    HubComponents.mount(headerRoot, h(SiteHeader), true);
  }
  mountPublicBody(document.querySelector('main'));
})();
