(() => {
  const { createElement: h, useEffect, useLayoutEffect, useRef, useState } = React;
  const { Button, Card, Result } = antd;
  const { mount, Adopt, useAppearance } = HubComponents;

  // Only built-in artwork is encoded here. Package icons stay separate image URLs.
  const marks = {
    insight: ['#51abff','#1452ec','<path d="M11 27h6v11h-6zM21 22h6v16h-6zM31 17h6v21h-6z" opacity=".4"/><path d="M9 24l9-9 6 4 13-10m-8 0h8v8" stroke="white" fill="none" stroke-width="3.3" stroke-linecap="round" stroke-linejoin="round"/>'],
    reports: ['#ba86ff','#6830d6','<rect x="10" y="12" width="23" height="27" rx="4" transform="rotate(-11 22 26)" opacity=".43"/><rect x="15" y="8.5" width="22" height="28" rx="4" transform="rotate(8 26 22)"/><path d="M20 17l12 1.6M19.5 22l12 1.6M19 27l7 1" fill="none" stroke="#8848db" stroke-width="2.4" stroke-linecap="round"/>'],
    store: ['#35d6af','#039475','<path d="M24 10v18m-8-7 8 8 8-8" fill="none" stroke="white" stroke-width="4" stroke-linecap="round" stroke-linejoin="round"/><path d="M10 30v3q0 4 4 4h20q4 0 4-4v-3" fill="none" stroke="white" opacity=".8" stroke-width="3.2" stroke-linecap="round"/>'],
    assets: ['#ffbf42','#f27922','<path d="M7 15q0-4 4-4h8l5 4h12q4 0 4 4v14q0 4-4 4H11q-4 0-4-4Z" fill="#ffe096"/><rect x="15" y="10" width="20" height="20" rx="3" transform="rotate(11 25 20)" fill="#fff7db"/><path d="M8 24q0-4 4-4h26q4 0 3 4l-2 10q-1 3-4 3H12q-3 0-3.5-3Z" fill="white"/><path d="M19 28h11" stroke="#ff9e28" stroke-width="3" stroke-linecap="round"/>'],
    captions: ['#62c7ff','#2971ee','<path d="M8 14q0-4 5-4h22q5 0 5 5v15q0 4-5 4H22l-8 6v-6h-1q-5 0-5-5z" fill="white"/><g stroke="#338af2" stroke-linecap="round" stroke-width="2.9"><path d="M14 20h6m5 0h9M14 26h12m5 0h3"/></g>'],
    news: ['#7f8aff','#5a3fea','<path d="M22 6c3 13 5 15 17 18-12 3-14 5-17 18C19 29 17 27 5 24 17 21 19 19 22 6Z"/><path d="M35 6q1.5 6 7 7-5.5 1-7 7-1.5-6-7-7 5.5-1 7-7Z" fill="#dcff9c"/><circle cx="35" cy="35" r="2.8" fill="#a4eeff"/>'],
    slot: ['#ff7983','#d92352','<rect x="6.5" y="12" width="35" height="24" rx="6" fill="#fff3da"/><path d="M18.5 13v22m11-22v22" stroke="#f5c8be" stroke-width="1.5"/><path d="M10 20h6l-4 9m9-9h6l-4 9m9-9h6l-4 9" stroke="#ed385b" stroke-width="2.6" stroke-linecap="round" stroke-linejoin="round" fill="none"/>'],
    test: ['#8493ad','#3b4a66','<path d="M24 7 41 16 24 25 7 16Z"/><path d="m7 23 17 9 17-9v5l-17 9-17-9Z" opacity=".68"/><path d="m8 32 16 8 16-8" stroke="#cce5ff" stroke-width="2" fill="none" opacity=".6"/>'],
    users: ['#36c8d1','#007d9b','<circle cx="31" cy="17" r="6" opacity=".6"/><path d="M21 35q0-11 10-11t10 11q0 2-3 2H24q-3 0-3-2" opacity=".6"/><circle cx="19" cy="16" r="7"/><path d="M7 35q0-10.5 12-10.5T31 35q0 2-2 2H9q-2 0-2-2"/>'],
    ad: ['#4c87ff','#4c43c7','<rect x="8" y="12" width="25" height="23" rx="5" fill="#a1d4ff" transform="rotate(-14 20 24)"/><rect x="14" y="12" width="26" height="24" rx="5" transform="rotate(10 27 24)"/><path d="M24 18.5 32 25 22.5 29Z" fill="#4e66df"/>'],
    plus: ['#414458','#151420','<path d="M17 15v16" stroke="#67eddc" stroke-width="5" stroke-linecap="round"/><circle cx="13" cy="32" r="5.8" fill="#67eddc"/><path d="M20 29V14l12-2" stroke="white" stroke-width="5" stroke-linecap="round" stroke-linejoin="round" fill="none"/><circle cx="16" cy="30" r="6"/><path d="M33 24v12m-6-6h12" stroke="#fe577d" stroke-width="3.7" stroke-linecap="round"/>'],
    type: ['#485167','#242631','<path d="M9 36h8m11 0h11M13 36 23 10l11 26M17 27h13" fill="none" stroke="white" stroke-width="2.3"/><path d="M22 11h3l11 25h-6L21 14Z"/><circle cx="23" cy="10" r="3" fill="#ffc567"/><circle cx="17" cy="27" r="2.2" fill="#6ce0d5"/>'],
    play: ['#896aff','#4443e1','<path d="M12 12q0-6 6-3l21 12q5 3 0 6L18 39q-6 3-6-3Z" opacity=".4"/><path d="M17 15q0-4 4-2l15 9q4 2 0 4l-15 9q-4 2-4-2Z"/>'],
    meow: ['#ff9962','#ee536e','<path d="M9 24 10 10l9 6q5-2 10 0l9-6 1 14q2 14-15 14T9 24Z"/><g fill="#ca5163"><circle cx="17" cy="25" r="2"/><circle cx="31" cy="25" r="2"/><path d="M21 28h6l-3 3z"/></g>'],
    face: ['#58c6eb','#2375d7','<g fill="none" stroke="white" stroke-width="2.7" stroke-linejoin="round" stroke-linecap="round"><path d="M9 17V9h8M31 9h8v8M9 31v8h8m14 0h8v-8"/></g><circle cx="24" cy="21" r="7"/><path d="M14 34q0-6 10-6t10 6Z"/><path d="M13 18h22v6H13z" fill="#9fe7ff"/><path d="M14 18h5v6h-5zM24 18h5v6h-5z" fill="#3187db"/>'],
    lan: ['#4dd4ab','#099885','<path d="M12 9 37 25 25 27 19 38Z"/><path d="m24 24 10 14" stroke="white" stroke-width="4" stroke-linecap="round"/><path d="m28 12 2-5m4 10 6-2" stroke="#b3ffe4" stroke-width="3" stroke-linecap="round"/>'],
    compress: ['#838ea2','#3e4962','<g fill="none" stroke-width="3" stroke-linecap="round" stroke-linejoin="round"><rect x="9" y="11" width="30" height="26" rx="5" stroke="white"/><path d="M16 24h16m-10-6-6 6 6 6m4-12 6 6-6 6" stroke="#adebff"/></g>']
  };
  for (const mark of Object.values(marks)) {
    const svg = '<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 48 48" fill="white">' + mark[2] + '</svg>';
    mark[2] = 'data:image/svg+xml;charset=utf-8,' + encodeURIComponent(svg);
  }

  const designs = [
    [/竞品洞察/, 'insight', '查看竞品动态'], [/竞品素材报告/, 'reports', '浏览竞品素材报告'],
    [/BOLE\s*ASSETS/i, 'assets', '浏览团队共享素材'],
    [/字幕工坊/, 'captions', '制作和编辑视频字幕'], [/资讯周报/, 'news', '阅读每周资讯'],
    [/SLOTS.*素材/i, 'slot', '按主题查找游戏素材'], [/账号池/, 'users', '查看可用账号'],
    [/AdScout/i, 'ad', '检索竞品广告素材'], [/^Dou\+/i, 'plus'], [/字形工坊/, 'type', '生成字形与文字排版'],
    [/^SimPlay$/i, 'play', '视频播放'], [/MP42GIF/i, 'meow', '把 MP4 视频转成 GIF'],
    [/人脸打码/, 'face', '为人脸打码'], [/局域网键鼠/, 'lan', '在多台设备间共享键鼠'],
    [/视频压缩/, 'compress', '检查视频压缩效果'], [/测试发布样例/, 'test'],
    [/报告|文档|周报/, 'reports'], [/素材|资源/, 'assets'], [/视频|播放/, 'play'],
  ];
  const colors = ['insight', 'reports', 'store', 'assets', 'slot', 'users', 'test', 'plus'];
  function prepare(item) {
    const design = designs.find(([pattern]) => pattern.test(item.name));
    const nameKey = Array.from(item.name).reduce((hash, c) => (hash * 31 + c.codePointAt(0)) >>> 0, 0);
    const symbol = design?.[1] || (item.path === '/reports/' ? 'reports' : '');
    const description = item.desc?.trim() || design?.[2] || item.category;
    return { ...item, symbol, color: symbol || colors[nameKey % colors.length], description,
      keywords: [item.name, description, item.category, item.credit, item.version, item.owner].join(' ').toLowerCase() };
  }

  function CatalogIcon({ item }) {
    const [failed, setFailed] = useState(false);
    const custom = item.image && !failed;
    const [start, end, source] = marks[item.color];
    const style = custom ? undefined : { backgroundImage: 'linear-gradient(148deg,' + start + ',' + end + ' 89%)' };
    return h('span', { className: 'hub-tile-icon', style, 'aria-hidden': true },
      custom ? h('img', { src: item.image, alt: '', loading: 'lazy', onError: () => setFailed(true) }) :
        item.symbol ? h('img', { src: source, alt: '' }) : Array.from(item.name.trim())[0] || HubIcon('Appstore'));
  }

  // Measure the fixed hit target, never the rotated face. Only the inner surface moves.
  const tiltAllowed = matchMedia('(hover: hover) and (pointer: fine) and (prefers-reduced-motion: no-preference)');
  function tiltCard(event) {
    if (event.pointerType === 'touch' || !tiltAllowed.matches) return;
    const card = event.currentTarget;
    const rect = card.getBoundingClientRect();
    const axis = fraction => Math.min(1, Math.max(-1, fraction * 2 - 1));
    const x = axis((event.clientX - rect.left) / rect.width);
    const y = axis((event.clientY - rect.top) / rect.height);
    if (!card.hasAttribute('data-tilt')) card.setAttribute('data-tilt', '');
    card.style.setProperty('--tilt-x', (3.2 * y).toFixed(2) + 'deg');
    card.style.setProperty('--tilt-y', (-2.1 * x).toFixed(2) + 'deg');
  }

  function resetCard(event) {
    event.currentTarget.removeAttribute('data-tilt');
    event.currentTarget.style.removeProperty('--tilt-x');
    event.currentTarget.style.removeProperty('--tilt-y');
  }

  function Entry({ item, software, status }) {
    const down = status && !status.ok;
    const where = status?.relay === 'publisher' ? (status.owner || '发布者') + '的电脑' : '另一台电脑';
    const label = software ? '下载详情' : down ? '查看状态' : '打开应用';
    const arrow = down ? 'Eye' : software || item.path === '/software/' ? 'Right' : 'ArrowUp';
    const leading = h('div', { className: 'hub-catalog-leading' },
      h(CatalogIcon, { item }),
      h('div', { className: 'hub-catalog-copy' }, h('h3', null, item.name),
        h('p', { className: 'hub-catalog-desc' }, item.description),
        item.tip && h('p', null, item.tip),
        status?.pc && h('p', null, '中转 · 实际运行在' + where + '上'),
        down && h('p', { className: 'hub-catalog-warning' },
          status.pc ? '暂时打不开 · 请联系' + where + '的负责人' : '暂时打不开，管理员已经能看到')));
    const action = h('span', { className: 'hub-card-action' + (arrow === 'ArrowUp' ? ' is-open' : ''),
      'aria-hidden': true }, HubIcon(arrow));
    const link = {
      id: item.id, href: item.href, 'data-path': item.path, 'aria-label': label + '：' + item.name,
      'aria-description': [item.description, item.tip, item.credit, down && '暂时打不开'].filter(Boolean).join(' · '),
      title: [item.name, item.description, item.credit].filter(Boolean).join(' · '),
    };
    if (software) {
      return h('a', { ...link, className: 'hub-catalog-card software-tile' }, leading,
        h('span', { className: 'hub-package-version' }, item.version || '—'),
        h('span', { className: 'hub-package-owner' }, item.owner || '—'), action);
    }
    return h('a', { ...link, className: 'hub-catalog-card hub-app-card' + (down ? ' down' : ''),
      onPointerEnter: tiltCard, onPointerMove: tiltCard, onPointerLeave: resetCard, onPointerCancel: resetCard },
      h('div', { className: 'hub-app-face' }, leading, action));
  }

  // Each directory remembers only view choices in this document, never the previous set of allowed items.
  const choices = { apps: {}, software: {} };
  function Catalog({ cards, software }) {
    const { appearance } = useAppearance();
    const user = HubUI.useAccount();
    const key = software ? 'software' : 'apps';
    const saved = history.state?.hubFilters ?? choices[key];
    const [category, setCategory] = useState(saved.category ?? null);
    const [search, setSearch] = useState(saved.search || '');
    const [health, setHealth] = useState({});
    const input = useRef(null);
    const endpoint = user ? HubAccount.routes(user).health : '';
    useEffect(() => {
      if (software || !endpoint) return undefined;
      const controller = new AbortController();
      const refresh = () => fetch(endpoint, { cache: 'no-store', signal: controller.signal })
        .then(result => result.ok ? result.json() : {}).then(setHealth).catch(() => {});
      refresh();
      const timer = setInterval(refresh, 60000);
      return () => { controller.abort(); clearInterval(timer); };
    }, [software, endpoint]);

    const hidden = new Set(user?.hidden || []);
    const pinned = new Set(user?.navigation?.map(app => app.url));
    const visible = software ? cards : user ? cards.filter(item => !hidden.has(item.path) && !pinned.has(item.href) && !user.fixed_display?.[item.path]?.in_nav)
      .map(item => user.fixed_display?.[item.path] ? prepare({...item,...user.fixed_display[item.path]}) : item) : [];
    const categories = [...new Set(visible.map(item => item.category))];
    const active = categories.includes(category) ? category : null;
    const needle = search.trim().toLowerCase();
    const results = visible.filter(item => (!active || active === item.category) && item.keywords.includes(needle));
    const term = software ? '软件' : '应用';
    const ready = software || Boolean(user);
    useLayoutEffect(() => { choices[key] = { category, search }; }, [key, category, search]);
    useLayoutEffect(() => {
      if (!ready || document.body.dataset.hubView !== key) return;
      const main = input.current.closest('main');
      main.scrollTop = history.state?.hubScroll || 0;
      const focus = history.state?.hubCard;
      if (focus) [...main.querySelectorAll('.hub-catalog-card')].find(card => card.href === focus)?.focus({ preventScroll: true });
    }, [ready, key]);

    function update(category, text) {
      setCategory(category);
      setSearch(text);
    }
    const heading = h('div', { id: software ? 'hub-software-heading' : 'hub-apps-heading', className: 'hub-catalog-top' },
      h(HubUI.Heading, { item: HubUI.pages[software ? 2 : 1], settings: appearance, catalog: true }),
      h('label', { className: 'hub-catalog-search' },
        h('svg', { viewBox: '0 0 24 24', width: 16, height: 16, fill: 'none', stroke: 'currentColor',
          strokeWidth: 2, strokeLinecap: 'round', 'aria-hidden': true },
          h('circle', { cx: 10.5, cy: 10.5, r: 7.5 }), h('path', { d: 'M16 16l5 5' })),
        h('input', { type: 'search', value: search, ref: input, maxLength: 100,
          placeholder: '搜索' + term, 'aria-label': '搜索' + term, onChange: e => update(active, e.target.value) })));
    const filters = h('div', { className: 'hub-filter-bar', role: 'group', 'aria-label': '按类别筛选' },
      ...[null, ...categories].map(name => h('button', { key: name === null ? 'all' : 'category:' + name,
        className: 'hub-filter-button', type: 'button', 'aria-pressed': active === name,
        onClick: () => update(name, search) }, name ?? '全部', name === null && h('small', null, visible.length))));
    const empty = h('div', { className: 'hub-catalog-empty' },
      visible.length ? '没有符合条件的' + term : software ? '暂无可下载软件。' : '暂无可用应用。',
      (active || search) && h('button', { type: 'button', onClick: () => { update(null, ''); input.current.focus(); } }, '清除筛选'));
    return h(React.Fragment, null, heading, ready && filters,
      h('span', { className: 'hub-visually-hidden', role: 'status' }, ready && '找到 ' + results.length + ' 项'),
      ready && (results.length ? h('div', { className: software ? 'software-grid hub-software-list' : 'hub-catalog-grid' },
        software && h('div', { className: 'hub-software-columns', 'aria-hidden': true },
          h('span', null, '软件名称'), h('span', null, '版本'), h('span', null, '发布者')),
        ...results.map(item => h(Entry, { key: item.href, item, software, status: health[item.path] }))) : empty));
  }

  function application(link, origin) {
    const href = link.getAttribute('href');
    if (!href) return null;
    let url;
    try { url = new URL(href, origin || location.href); } catch { return null; }
    if (!['http:', 'https:'].includes(url.protocol)) return null;
    // 兼容仍包含固定下载卡片的旧首页模板。
    if ((link.dataset.path === '/software/' || url.origin === (origin || location.origin)) &&
        ['/software', '/software/'].includes(url.pathname)) return null;
    const credit = [...(link.querySelector('.by')?.childNodes || [])].map(node => node.textContent.trim())
      .filter(text => text && !text.includes('时间未记录') && text !== '发布').join(' · ');
    const icon = link.querySelector('.catalog-icon')?.dataset.icon;
    return prepare({
      href: url.href,
      path: link.dataset.path, category: link.dataset.category || '其他',
      name: link.querySelector('strong').textContent, desc: link.querySelector('.desc')?.textContent,
      tip: link.querySelector('.tip')?.textContent, credit, image: icon?.startsWith("/hub/project-media/") ? icon : icon && new URL(icon, url).href,
    });
  }

  function download(link) {
    const facts = link.querySelector('.package-facts');
    const category = link.dataset.category;
    return prepare({
      id: link.id, href: link.href, category: category === '软件下载' ? '其他软件' : category || '软件工具',
      name: link.querySelector('strong').textContent, desc: link.querySelector('.desc')?.textContent,
      image: link.querySelector('img.software-icon')?.getAttribute('src'),
      version: facts?.dataset.version, owner: facts?.dataset.owner,
      credit: [...link.querySelectorAll('.package-facts span')].map(node => node.textContent).join(' · '),
    });
  }

  function mountPage() {
    const apps = document.querySelector('main .hub-catalog#apps');
    const listing = document.querySelector('main.hub-software #hub-software-heading');
    if (apps) {
      const origin = document.getElementById('hub-page-header')?.dataset.mainOrigin;
      const cards = [...apps.querySelectorAll('.site')].map(link => application(link, origin)).filter(Boolean);
      mount(apps, h(Catalog, { cards, software: false }), true);
    } else if (listing) {
      const container = listing.parentElement;
      const cards = [...container.querySelectorAll('.software-tile')].map(download);
      mount(container, h(Catalog, { cards, software: true }), true);
    }

    const heading = document.querySelector('main.hub-software .software-heading');
    const mark = heading?.querySelector('.software-mark');
    if (mark) {
      const item = prepare({ name: heading.querySelector('h1').textContent,
        image: mark.querySelector('img')?.getAttribute('src') });
      mount(mark, h(CatalogIcon, { item }), true);
    }

    const panel=document.querySelector('.hub-result');
    if(panel){
      const title=panel.querySelector('h1')?.textContent;
      const text=panel.querySelector('p');
      const links=[...panel.querySelectorAll('a')];
      const signIn=location.pathname.startsWith('/hub/login')||location.pathname.startsWith('/hub/dingtalk');
      mount(panel,h(Card,{size:'small',className:'hub-result-card'},h(Result,{
        icon:HubIcon(signIn?'Login':'QuestionCircle'),title:h('h1',null,title),
        subTitle:text&&h(Adopt,{nodes:[text]}),
        extra:links.map((link,index)=>h(Button,{key:link.href,href:link.href,type:index?'link':'primary',block:true},link.textContent)),
      })));
    }
  }

  window.HubPublicPages = { mount: mountPage, filters: () => choices[document.body.dataset.hubView] };
})();
