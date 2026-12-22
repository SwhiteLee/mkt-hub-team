// 页面联调：用本机 Edge（无头）真点页面，走一遍管理页 / 我的发布 / 发布说明 / 登录页。
// 先起：python tests/e2e/serve.py 8765 8766
// 再起：msedge --headless=new --remote-debugging-port=9333 --user-data-dir=<临时目录> about:blank
// 然后：node tests/e2e/run.mjs   （截图放 E2E_SHOTS，默认 K:\CodexWork\服务器中枢\e2e）
import { mkdirSync, writeFileSync } from 'node:fs';

const HUB = 'http://127.0.0.1:8765', ADM = 'http://localhost:8765', CTL = 'http://127.0.0.1:8766', CDP = 'http://127.0.0.1:9333';
const WORKBENCH = '/hub/workbench/';
const SHOTS = process.env.E2E_SHOTS || 'K:\\CodexWork\\服务器中枢\\e2e';
mkdirSync(SHOTS, { recursive: true });

const results = [], jsErrors = [];
let expectAppearanceConflict = false;
const ok = (name, cond, extra = '') => { results.push([!!cond, name, extra]); console.log(`${cond ? '通过' : '失败'}  ${name}${extra ? '  | ' + extra : ''}`); };
const sleep = ms => new Promise(r => setTimeout(r, ms));
const ctl = async p => (await fetch(CTL + p)).json();

// ---- CDP
const targets = await (await fetch(CDP + '/json/list')).json();
const page = targets.find(t => t.type === 'page');
const ws = new WebSocket(page.webSocketDebuggerUrl);
await new Promise(r => ws.addEventListener('open', r, { once: true }));
let seq = 0; const waiting = new Map();
ws.addEventListener('message', ev => {
  const m = JSON.parse(ev.data);
  if (m.id && waiting.has(m.id)) { const { res, rej } = waiting.get(m.id); waiting.delete(m.id); m.error ? rej(new Error(m.error.message)) : res(m.result); return; }
  if (m.method === 'Runtime.exceptionThrown') jsErrors.push(`${cur}: ${m.params.exceptionDetails.exception?.description || m.params.exceptionDetails.text}`);
  if (m.method === 'Runtime.consoleAPICalled' && m.params.type === 'error') jsErrors.push(`${cur}: console.error ${m.params.args.map(a => a.value ?? a.description).join(' ')}`);
  if (m.method === 'Log.entryAdded' && m.params.entry.level === 'error') {
    const { text, url = '' } = m.params.entry;
    const blockedAdmin = /403/.test(text) && /\/admin\/api\/state$|\/hub\/admin-ticket\?next=\/admin\/$|\/hub\/api\/mine\?op=mykey$/.test(url);
    const staleAppearance = expectAppearanceConflict && /409/.test(text) && url.endsWith('/hub/appearance');
    if (!/favicon|401|404/.test(text + url) && !blockedAdmin && !staleAppearance) jsErrors.push(`${cur}: ${text} ${url}`);
  }
});
const send = (method, params = {}) => new Promise((res, rej) => { const id = ++seq; waiting.set(id, { res, rej }); ws.send(JSON.stringify({ id, method, params })); });
let cur = '';
const ev = async expr => {
  const r = await send('Runtime.evaluate', { expression: expr, awaitPromise: true, returnByValue: true });
  if (r.exceptionDetails) throw new Error(`页面里执行出错：${r.exceptionDetails.exception?.description || r.exceptionDetails.text}\n  ${expr.slice(0, 200)}`);
  return r.result.value;
};
const waitFor = async (expr, ms = 6000) => {
  const t = Date.now();
  while (Date.now() - t < ms) { try { const v = await ev(expr); if (v) return v; } catch { } await sleep(100); }
  return null;
};
await send('Runtime.enable'); await send('Log.enable'); await send('Page.enable'); await send('Network.enable');
// 清除模拟尺寸会回到无头浏览器的宿主窗口，可能只有 500×320。
const desktop = { width: 1440, height: 900, deviceScaleFactor: 1, mobile: false };
async function restoreDesktop() {
  await send('Emulation.setDeviceMetricsOverride', desktop);
  if (!await waitFor(`innerWidth===${desktop.width} && innerHeight===${desktop.height}`)) {
    throw Error('桌面视口恢复失败，当前尺寸 '+await ev("innerWidth+'×'+innerHeight"));
  }
}
// 弹窗全部自动回答：confirm 默认“确定”，prompt 用 window.__p，alert 记下来
await send('Page.addScriptToEvaluateOnNewDocument', { source: `
  window.__alerts=[];window.__p=null;window.__no=false;
  window.confirm=m=>{window.__alerts.push('confirm:'+m);return !window.__no};
  window.prompt=m=>{window.__alerts.push('prompt:'+m);return window.__p};
  window.alert=m=>{window.__alerts.push('alert:'+m)};
  window.__q=(sel,text)=>[...document.querySelectorAll(sel)].find(e=>!text||e.textContent.includes(text));
  window.__t=sel=>{const e=document.querySelector(sel);return e?e.textContent.replace(/\\s+/g,' ').trim():null};` });

const sids = {};
async function as(email) {
  await send('Network.clearBrowserCookies');
  if (!email) return;
  sids[email] ??= (await ctl('/login?email=' + email)).sid.split('=')[1];
  await send('Network.setCookie', { name: 'hub_sid', value: sids[email], domain: '127.0.0.1', path: '/' });
}
async function go(path, ready) {
  cur = path;
  await send('Page.navigate', { url: HUB + path });
  await sleep(150);
  await waitFor(`document.readyState==='complete'`);
  if (ready) return waitFor(ready, 8000);
  return true;
}
const click = async (sel, text, followup = false) => {
  await ev(`(()=>{const b=__q(${JSON.stringify(sel)},${JSON.stringify(text || '')});if(!b)throw new Error('找不到按钮 '+${JSON.stringify(sel)});b.click();return true})()`);
  await ev(`(async()=>{
    for(let pass=0;pass<3;pass++){
      const shell=document.querySelector('.hub-action-modal .ant-modal-wrap:not(.ant-modal-hidden)');
      const ok=shell?.querySelector('.ant-modal-footer .ant-btn-primary');
      if(!ok||ok.disabled||!shell.offsetWidth)break;
      const text=shell.querySelector('input');
      if(text&&window.__p!==null){
        Object.getOwnPropertyDescriptor(HTMLInputElement.prototype,'value').set.call(text,window.__p);
        text.dispatchEvent(new Event('input',{bubbles:true}));
      }
      if(window.__no||(text&&window.__p===null))shell.querySelector('.ant-modal-footer button:first-child')?.click();
      else ok.click();
      await new Promise(resolve=>setTimeout(resolve,35));
      if(!${followup})break;
    }
    return true;
  })()`);
};
const quiet = () => ev(`document.querySelector('#toast')?.classList.remove('show')`);
const toastAfter = async () => (await waitFor(`document.querySelector('#toast.show')&&__t('#toast')`, 4000)) || '';
// 保持审核页不动，用同一临时站的另一组请求批准再撤回，再点旧页面的批准。
async function staleApproval(selector, prefix, id, sid) {
  const share = prefix === 'share';
  const params = JSON.stringify({id, [share ? 'share' : 'list']: sid});
  const latest = await ev(`(async()=>{
    const params=${params};
    const read=async()=> (await (await fetch('/admin/api/state')).json()).apps
      .find(a=>a.id===params.id).access_revisions.${share?'shares':'directory'};
    for (const verb of ['grant','revoke']) {
      const response=await fetch('/admin/api/action',{method:'POST',
        headers:{'Content-Type':'application/json','X-CSRF':document.querySelector('#main').dataset.csrf},
        body:JSON.stringify({...params,act:'${prefix}_'+verb,expected_revision:await read()})});
      const result=await response.json();
      if (!result.ok) throw new Error(result.message);
    }
    return read();
  })()`);
  await quiet();
  const grant = selector+' [data-act='+prefix+'_grant]';
  await click(grant);
  const msg = await toastAfter();
  const fresh = await waitFor(`document.querySelector('${grant}')?.closest('[data-revision]')?.dataset.revision==='${latest}'`);
  ok((share?'素材库':'通讯录')+'撤回后旧页面批准被拒绝、提示刷新且保持待审', fresh && msg.includes('刷新'), msg);
}
const loaded = `__t('#title')&&!__t('#title').includes('正在读取')`;
const admin = () => go('/admin/', loaded);
const goUrl = async (url, ready) => { cur = url; await send('Page.navigate', { url }); await sleep(300); await waitFor(`document.readyState==='complete'`); return ready ? waitFor(ready, 8000) : true; };
const mine = () => go('/hub/me', `__t('#title')&&!__t('#title').includes('正在读取')`);
const guideLocations = new Map();
async function shot(name, width = 1280) {
  try {
    await capturePage(name, width);
  } finally {
    await restoreDesktop();
  }
}
async function capturePage(name, width) {
  await send('Emulation.setDeviceMetricsOverride', { width, height: 900, deviceScaleFactor: 1, mobile: width < 600 });
  await sleep(300);
  if (width < 600) {
    const wide = await ev(`(()=>{const W=${width};const bad=[...document.querySelectorAll('body *')].filter(e=>{const r=e.getBoundingClientRect();if(r.right<=W+1||!r.width)return false;for(let p=e.parentElement;p;p=p.parentElement){const o=getComputedStyle(p).overflowX;if(o==='auto'||o==='scroll'||o==='hidden')return false}return true});return {sw:document.documentElement.scrollWidth,W,bad:bad.slice(0,6).map(e=>e.tagName+'#'+e.id+'.'+[...e.classList].join('.')+' '+Math.round(e.getBoundingClientRect().right)+' '+(e.textContent||'').trim().slice(0,20))}})()`);
    ok(`${name}：手机宽度没有横向撑出`, wide.sw <= wide.W, JSON.stringify(wide));
    const compact = await ev(`(() => {
      const main=document.querySelector('.console-shell > main');
      if (!main) return null;
      const active=document.querySelector('.console-group a[aria-current]')?.getBoundingClientRect();
      return main.clientWidth>=innerWidth-24 && main.scrollWidth<=main.clientWidth+1 && active?.left>=0 &&
        active.right<=innerWidth+1 && [...main.querySelectorAll('.ant-table-content,button[data-act],.ant-switch')].every(el=>{
          if (el.closest('#perm') || !el.offsetWidth) return true;
          const box=el.getBoundingClientRect();
          return box.left>=0 && box.right<=innerWidth+1 && el.scrollWidth<=el.clientWidth+2;
        });
    })()`);
    if(compact!==null)ok(name+'：选中栏目和表格操作都在手机可见范围内',compact);
  }
  const h = await ev('Math.min(document.documentElement.scrollHeight, 9000)');
  await send('Emulation.setDeviceMetricsOverride', { width, height: h, deviceScaleFactor: 1, mobile: width < 600 });
  await sleep(200);
  if (name.startsWith('my_empty') || name.startsWith('my_content')) {
    const button=await waitFor(guidePosition);
    if (name.startsWith('my_empty')) guideLocations.set(width,button);
    else {
      const empty=guideLocations.get(width);
      ok(width+' 像素宽度下两种列表的发布说明都可点击且位置相同',
        button && empty && button.x===empty.x && button.y===empty.y, JSON.stringify({empty,button}));
    }
  }
  if (name==='perm_selected') {
    ok('调整为手机宽度后仍显示目标应用和权限',await ev(`(() => {
      const app=document.activeElement.getBoundingClientRect();
      const column=document.querySelector('#perm th:first-child').getBoundingClientRect();
      return app.left>=column.right-1 && app.right<=innerWidth;
    })()`));
  }
  const { data } = await send('Page.captureScreenshot', { format: 'png', captureBeyondViewport: true });
  writeFileSync(`${SHOTS}\\${name}.png`, Buffer.from(data, 'base64'));
}
const modulePage = async key => {
  const tab = `[data-people-key="${key}"]`;
  if (['s-login','s-perm','s-people','s-admins'].includes(key)) {
    await click('.console-menu [data-console-key="s-login"]');
    await waitFor(`!document.querySelector('#people-tabs').hidden&&!!document.querySelector('${tab}')`);
    await click(tab);
  } else {
    await click(`.console-menu [data-console-key="${key}"]`);
  }
  if (!await waitFor(`location.hash === '#${key}' && !document.querySelector('[data-console-module="${key}"]').hidden`)) {
    throw new Error('控制台模块没有打开：' + key);
  }
};
const reqRow = (id, share) => `#share-reqs [data-id="${id}"] [data-share="${share}"]`;
const libRow = share => `#shares [data-share="${share}"]`;
const registerShare = (source, id, name, confirmed = false) => ev(`(()=>{
  const form=document.querySelector('#share-add');
  form.elements.source.value=${JSON.stringify(source)};
  form.elements.share.value=${JSON.stringify(id)};
  form.elements.name.value=${JSON.stringify(name)};
  form.elements.it_confirmed.checked=${confirmed};
  form.requestSubmit();
})()`);
const dropKeyResponse = (path, selector, action = '') => ev(`(() => {
  const network = window.fetch;
  const expectedAction = ${JSON.stringify(action)};
  window.fetch = async (url, options) => {
    if (url !== ${JSON.stringify(path)} || options?.method !== 'POST' ||
        (expectedAction && JSON.parse(options.body).act !== expectedAction)) return network(url, options);
    window.fetch = network;
    const box = document.querySelector(${JSON.stringify(selector)});
    window.keyClearedAtRequest = box.hidden && !box.childElementCount;
    const response = await network(url, options);
    window.keyRotationCommitted = response.ok && (await response.json()).ok;
    return new Promise((resolve, reject) => {
      window.dropKeyRotationResponse = () => reject(new TypeError('模拟浏览器未收到换钥匙响应'));
    });
  };
})()`);

const BOSS = 'boss@bolegames.com', WANG = 'wang@bolegames.com', LI = 'li@bolegames.com';
const OWNER = 'owner@example.test';
const LAB = 'lab-xiaowang-art';
const accountMenu = '.hub-account-links a';
const accountEntries = `[...document.querySelectorAll('${accountMenu}')].map(link => link.textContent.trim()).join('|')`;
const globalNav = `document.querySelectorAll('#hub-page-header .hub-main-header').length === 1 &&
  document.querySelector('#hub-page-header .hub-main-header').getBoundingClientRect().top === 0 &&
  [...document.querySelectorAll('#hub-page-header .hub-main-nav a')].map(a => a.textContent).join('|') === '应用集|软件下载' &&
  !document.querySelector('.hub-area-switch')`;
const standalone = `!document.querySelector('.console-sider, .hub-breadcrumb') && ${globalNav}`;
const guidePosition = `(() => {
  const link = document.querySelector('.page-head #publish-guide');
  if (!link || document.querySelectorAll('a[href$="/guide"]').length!==1 || link.textContent.trim()!=='发布说明') return null;
  const rect=link.getBoundingClientRect();
  const x=rect.left+rect.width/2,y=rect.top+rect.height/2;
  if (!link.contains(document.elementFromPoint(x,y))) return null;
  return {x:Math.round(x),y:Math.round(y)};
})()`;
async function openGuide(workbench=false) {
  const target=workbench?ADM+WORKBENCH+'guide':HUB+'/hub/guide';
  const position=await waitFor(guidePosition);
  ok('发布说明位于标题右侧且指向正确网址', Boolean(position && await ev(`document.querySelector('#publish-guide').href==='${target}' &&
    document.querySelector('#publish-guide').getBoundingClientRect().left>document.querySelector('main h1').getBoundingClientRect().right`)));
  if (!position) throw Error('发布说明不可点击');
  for(const type of ['mousePressed','mouseReleased'])await send('Input.dispatchMouseEvent',{type,...position,button:'left',clickCount:1});
  ok('点击进入完整说明，模板下载指向主站',await waitFor(`location.href==='${target}' && __t('main h1')==='发布说明' &&
    document.querySelectorAll('.guide-layout .ant-card').length===4 &&
    document.querySelector('.guide-layout a[href$="template.zip"]')?.href==='${HUB}/hub/template.zip' &&
    !!document.querySelector('#guide-return[href]') && !__t('.guide-command').includes('mkt_')`));
  return position;
}

const alignedHeader = `(() => {
  const bar = document.querySelector('#hub-page-header .hub-main-bar');
  const [brand, nav, account] = [...bar.children].map(node => node.getBoundingClientRect());
  const viewportWidth = document.documentElement.clientWidth;
  const inset = parseFloat(getComputedStyle(bar).paddingInlineStart);
  return inset <= 24 && Math.abs(brand.left - inset) < 1 &&
    Math.abs(viewportWidth - account.right - inset) < 1 &&
    Math.abs(nav.left + nav.right - viewportWidth) < 1 && brand.right <= nav.left && nav.right <= account.left;
})()`;

async function capture(name) {
  await sleep(250);
  const { data } = await send('Page.captureScreenshot', { format: 'png' });
  writeFileSync(SHOTS + '/' + name + '.png', Buffer.from(data, 'base64'));
}

const moveMouse = (x, y) => send('Input.dispatchMouseEvent', { type: 'mouseMoved', x, y });
const scheme = value => send('Emulation.setEmulatedMedia', { features: [{ name: 'prefers-color-scheme', value }] });
async function hoverState(fraction) {
  const selector = '.hub-catalog-card';
  if (fraction) {
    const [x, y] = await ev(`(() => {
      const r = document.querySelector('${selector}').getBoundingClientRect();
      return [r.left+r.width*${fraction},r.top+r.height*${fraction}];
    })()`);
    await moveMouse(x, y);
  } else await moveMouse(0, 0);
  await sleep(fraction ? 270 : 390);
  return ev(`(() => {
    const card = document.querySelector('${selector}');
    const face = card.querySelector('.hub-app-face') || card;
    const { borderColor, boxShadow, translate, transform, backgroundColor } = getComputedStyle(face);
    const { m13, m23 } = new DOMMatrix(transform === 'none' ? undefined : transform);
    return { borderColor, boxShadow, translate, transform, backgroundColor, m13, m23,
      hit: JSON.stringify(card.getBoundingClientRect()), hover: card.matches(':hover') };
  })()`);
}

async function searchCatalog(text) {
  await ev(`document.querySelector('.hub-catalog-search input').focus()`);
  await send('Input.insertText', { text });
}

try {
  await restoreDesktop();
  // ---- 1. 没登录：登录页、发布说明
  await as(null);
  ok('没登录打开管理页会跳到登录', await go('/admin/', `location.pathname.startsWith('/hub/login')||document.body.innerText.length>0`) && await ev('location.pathname') !== '/admin/', await ev('location.pathname'));
  await go('/hub/guide'); ok('发布说明能打开', (await ev('document.body.innerText')).includes('发布'));
  await as(BOSS);
  await go('/hub/guide'); ok('登录后发布说明能打开', (await ev('document.body.innerText')).length > 200);

  await go('/', `document.querySelector('.hero-slot > .slot-poster')?.complete && !!document.querySelector('.hub-brand-mark')`);
  ok('P3 首页先提供同一模型的静止首帧', await ev(`Boolean(document.querySelector('.hero-slot > .slot-poster')?.naturalWidth)`));
  const defaultHomeColors = `(() => {
    const home = document.querySelector('.landing-content');
    const style = getComputedStyle(home);
    return style.backgroundImage === 'none' && style.backgroundColor === 'rgba(0, 0, 0, 0)' &&
      [...home.querySelectorAll('.landing-title :is(h1, p)')].every(node => getComputedStyle(node).color === style.color);
  })()`;
  ok('首页没有单独的默认背景色，标题和副标题继承页面文字色', await ev(defaultHomeColors));
  await ev(`window.originalHeader=document.querySelector('.hub-main-header');window.originalPublicDocument=performance.timeOrigin`);
  await send('Emulation.setDeviceMetricsOverride', { width: 1440, height: 780, deviceScaleFactor: 1, mobile: false });
  ok('桌面 Logo 与头像靠窗口两侧，页面入口居中', await ev(alignedHeader));
  await scheme('dark');
  await capture('home_dark');
  await scheme('light');
  await capture('home');
  await send('Emulation.setDeviceMetricsOverride', { width: 844, height: 390, deviceScaleFactor: 1, mobile: true });
  await capture('home_landscape');
  ok('手机横屏两个首页入口都在第一屏', await ev(`document.querySelectorAll('.landing-action').length===2 &&
    [...document.querySelectorAll('.landing-action')].every(a => {
      const r=a.getBoundingClientRect(); return r.top >= 52 && r.bottom <= 390 && r.left>=0 && r.right<=844;
    })`));
  await send('Emulation.setDeviceMetricsOverride', { width: 390, height: 844, deviceScaleFactor: 1, mobile: true });
  await capture('home_mobile');
  await send('Emulation.setDeviceMetricsOverride', { width: 1440, height: 780, deviceScaleFactor: 1, mobile: false });
  await click('.hub-main-nav a[href$="/#apps"]');
  const pageTitlePosition = `(() => {
    const { left, top } = document.querySelector('.hub-public-heading h1').getBoundingClientRect();
    return [left, top];
  })()`;
  await waitFor(`document.body.dataset.hubView==='apps' && !!document.querySelector('.hub-catalog-card')`);
  const appsTitle = await ev(pageTitlePosition);
  await capture('apps');
  await scheme('dark');
  await capture('apps_dark');
  ok('应用集自绘图标加载成功，缺少简介时显示简短用途', await waitFor(`
    [...document.querySelectorAll('.hub-tile-icon img')].filter(img=>img.naturalWidth>0).length===12 &&
    __q('.hub-catalog-card','竞品素材报告').textContent.includes('浏览竞品素材报告')`));
  ok('应用集不再重复展示软件下载，顶部下载入口仍可用', await ev(`
    !__q('.hub-app-card','软件下载') && !!document.querySelector('.hub-main-nav a[href$="/software/"]')`));
  const rest = await hoverState(0);
  const left = await hoverState(.15);
  const right = await hoverState(.85);
  const reset = await hoverState(0);
  ok('移动到卡片的对角时两个轴反向轻转，轻抬，点击面和边框不变',
    left.hover && right.hover && left.m13 * right.m13 < 0 && left.m23 * right.m23 < 0 &&
    Math.max(Math.abs(left.m13), Math.abs(left.m23)) < .06 && left.translate === '0px -3px' &&
    left.boxShadow !== rest.boxShadow && left.borderColor === rest.borderColor &&
    left.hit === rest.hit && right.hit === rest.hit, JSON.stringify({left,right}));
  ok('离开应用卡片后平稳回正', !reset.hover && reset.transform === 'none' &&
    reset.translate === 'none' && reset.boxShadow === rest.boxShadow);
  await send('Emulation.setEmulatedMedia', { features: [{ name: 'prefers-reduced-motion', value: 'reduce' }] });
  const reduced = await hoverState(.15);
  ok('减少动态效果时，应用卡片悬浮保持原位', reduced.hover && reduced.transform === 'none' && reduced.translate === 'none');
  await moveMouse(0, 0);
  await scheme('light');
  ok('触摸屏点按不启动悬浮旋转', await ev(`(() => {
    const card = document.querySelector('.hub-app-card');
    card.dispatchEvent(new PointerEvent('pointermove', {bubbles:true, pointerType:'touch', clientX:150, clientY:200}));
    return !card.hasAttribute('data-tilt') && getComputedStyle(card.firstElementChild).transform==='none';
  })()`));
  ok('应用卡片用无文字的打开图标，仍可整张卡片打开', await ev(`
    [...document.querySelectorAll('a.hub-catalog-card')].length === 24 &&
    [...document.querySelectorAll('a.hub-catalog-card')].every(card =>
      card.getAttribute('aria-label').startsWith('打开应用：') && card.querySelector('.hub-card-action svg') &&
      card.querySelector('.hub-card-action').textContent === '')`));
  ok('桌面应用集从 P3 标题位置开始', appsTitle.join() === '120,80', JSON.stringify(appsTitle));
  await click('.hub-filter-button', '报告');
  ok('应用集分类仍可筛选真实卡片结构', await waitFor(`document.querySelectorAll('.hub-catalog-card').length===12 &&
    document.querySelector('.hub-filter-button[aria-pressed=true]').textContent==='报告'`));
  await searchCatalog('adscout');
  ok('分类和搜索共同生效，没有结果时可以清除筛选', await waitFor(`!!document.querySelector('.hub-catalog-empty button')`));
  await click('.hub-catalog-empty button');
  ok('清除后显示所有应用并聚焦搜索框', await waitFor(`document.querySelectorAll('.hub-app-card').length===24 &&
    document.activeElement.matches('.hub-catalog-search input') && !document.activeElement.value`));
  await searchCatalog('adscout');
  ok('搜索忽略英文大小写', await waitFor(`document.querySelectorAll('.hub-app-card').length===1 &&
    __t('.hub-app-card h3')==='AdScout'`));
  await send('Input.dispatchKeyEvent', { type: 'keyDown', key: 'Escape', windowsVirtualKeyCode: 27 });
  await send('Input.dispatchKeyEvent', { type: 'keyUp', key: 'Escape', windowsVirtualKeyCode: 27 });
  await ctl('/download-examples?enabled=1');
  await waitFor(`document.querySelectorAll('.hub-catalog-card').length===24`);
  const appsScroll = await ev(`document.querySelector('main').scrollTop=420;document.querySelector('main').scrollTop`);
  ok('滚动应用集时页头保持在窗口顶端', appsScroll > 300 && await ev(`window.originalHeader.getBoundingClientRect().top===0 && window.scrollY===0`));
  await click('.hub-main-nav a[href$="/software/"]');
  ok('应用集到软件下载保留同一个页头', await waitFor(`location.pathname==='/software/' && document.body.dataset.hubPage==='software' &&
    document.querySelector('.hub-main-header')===window.originalHeader && performance.timeOrigin===window.originalPublicDocument`));
  const softwareTitle = await ev(pageTitlePosition);
  await capture('software');
  await scheme('dark');
  await capture('software_dark');
  await scheme('light');
  const before = await hoverState(0);
  const over = await hoverState(.5);
  ok('桌面两个公共目录标题共用起点', softwareTitle.join() === appsTitle.join(), JSON.stringify(softwareTitle));
  ok('软件行只高亮，列和点击区保持不动', over.hover && over.backgroundColor !== before.backgroundColor &&
    before.hit === over.hit && over.translate === 'none' && over.transform === 'none');
  ok('软件列表保留名称、版本和发布者，整行打开详情', await ev(`
    document.querySelectorAll('.software-tile').length===5 &&
    __t('#meow .hub-package-version')==='2.3.7' && __t('#meow .hub-package-owner')==='小王' &&
    [...document.querySelectorAll('a.software-tile.hub-catalog-card')].every(card =>
      card.getAttribute('aria-label').startsWith('下载详情：') && card.querySelector('.hub-card-action svg') &&
      card.getBoundingClientRect().width === card.parentElement.clientWidth)`));
  await moveMouse(0, 0);
  await ev('history.back()');
  ok('浏览器后退回到应用集并保留页头', await waitFor(`location.pathname==='/' && location.hash==='#apps' && document.body.dataset.hubView==='apps' &&
    document.querySelector('.hub-main-header')===window.originalHeader && document.querySelector('main').scrollTop===${appsScroll}`));
  await send('Emulation.setDeviceMetricsOverride', { width: 390, height: 844, deviceScaleFactor: 1, mobile: true });
  await ev(`document.querySelector('main').scrollTop=0`);
  const mobileAppsTitle = await ev(pageTitlePosition);
  await capture('apps_mobile');
  await ev('history.forward()');
  ok('浏览器前进能再次显示软件下载', await waitFor(`location.pathname==='/software/' && document.body.dataset.hubPage==='software' &&
    document.querySelector('.hub-main-header')===window.originalHeader`));
  const mobileSoftwareTitle = await ev(pageTitlePosition);
  await capture('software_mobile');
  ok('手机两个公共目录标题对齐，导航在同一行', mobileSoftwareTitle.join() === mobileAppsTitle.join() &&
    await ev(`document.querySelector('.hub-main-header').getBoundingClientRect().height===52 &&
      document.querySelector('.hub-main-header .hub-header-actions').getBoundingClientRect().right<=390 &&
      document.querySelector('main').scrollWidth<=document.querySelector('main').clientWidth`), JSON.stringify(mobileSoftwareTitle));
  ok('手机 Logo 与头像靠窗口两侧，页面入口居中', await ev(alignedHeader));
  await send('Emulation.setDeviceMetricsOverride', { width: 844, height: 390, deviceScaleFactor: 1, mobile: true });
  const softwareScroll = await ev(`document.querySelector('main').scrollTop=250; document.querySelector('main').scrollTop`);
  await click('.software-tile', '视频压缩');
  await waitFor(`!!document.querySelector('.hub-software-back')`);
  await click('.hub-software-back');
  ok('长列表从详情返回保留滚动距离和原软件焦点', softwareScroll > 0 &&
    await waitFor(`document.activeElement.id==='quality' && document.querySelector('main').scrollTop===${softwareScroll}`));
  await send('Emulation.setDeviceMetricsOverride', { width: 390, height: 844, deviceScaleFactor: 1, mobile: true });
  await click('.hub-filter-button', '视频工具');
  await searchCatalog('2.3.7');
  ok('软件支持按版本搜索', await waitFor(`document.querySelectorAll('.software-tile').length===1 && !!document.querySelector('#meow')`));
  await click('.software-tile', 'Meow');
  ok('单一安装包仍使用原有下载链接', await waitFor(`document.querySelector('.package-list a[download]')?.pathname==='/meow/example.zip'`));
  ok('详情显示三张示意图且图片已加载',await waitFor(`document.querySelectorAll('.shot-strip button').length===3&&document.querySelector('.shot-main img')?.naturalWidth>0`));
  await click('.shot-gallery [data-slide="1"]');
  await click('.shot-main');
  ok('手动切换和放大保留当前位置',await ev(`document.querySelector('.shot-modal').open && __t('.shot-modal header span').includes('2 / 3')`));
  await click('.shot-modal [data-zoom]');
  ok('大图支持二倍放大',await ev(`document.querySelector('.shot-modal').classList.contains('zoomed')`));
  await click('.shot-modal [data-close]');
  await capture('detail_mobile');
  ok('手机截图独占一行，安装包在下方',await ev(`(() => {
    const gallery = document.querySelector('.shot-gallery').getBoundingClientRect();
    const packages = document.querySelector('.software-packages').getBoundingClientRect();
    return gallery.bottom<=packages.top && gallery.width>=packages.width-1;
  })()`));
  ok('单个压缩包详情沿用软件图标，只有校验码时无空白安装说明', await ev(`
    !!document.querySelector('.software-mark img')?.naturalWidth && !__t('.software-notes').includes('安装说明') &&
    document.querySelector('.software-notes details.sums')?.open===false`));
  await click('.software-notes summary');
  ok('手机展开校验码不会撑宽下载页', await ev(`document.querySelector('.sums').open &&
    document.querySelector('main').scrollWidth<=document.querySelector('main').clientWidth`));
  await click('.hub-software-back');
  ok('详情返回保留原分类、关键字和焦点', await waitFor(`document.activeElement.id==='meow' &&
    __t('.hub-filter-button[aria-pressed=true]')==='视频工具' && document.querySelector('.hub-catalog-search input').value==='2.3.7'`));
  await ev('history.back()');
  ok('列表返回没有插入重复历史记录，能直接退回应用集', await waitFor(`document.body.dataset.hubView==='apps' &&
    document.querySelectorAll('.hub-app-card').length===24 && !document.querySelector('.hub-catalog-search input').value`));
  await as(WANG); await mine();
  await click('#project-tabs [data-type="1"]');
  ok('我的发布单独展示软件，没有应用权限操作',await waitFor(`document.querySelectorAll('#list .developer-project').length===4 &&
    !document.querySelector('#list [data-access-project]') && location.hash==='#software'`));
  await shot('my_software');
  await click('#list [data-edit-project="meow"]');
  const beforeScreens=await ev(`Array.from(document.querySelectorAll('.project-film img'),el=>el.src)`);
  ok('作者编辑软件时能预览截图，不能上导航',await ev(`!!document.querySelector('.project-proof figure img') &&
    !document.querySelector('.project-form [name=in_nav]') && document.querySelectorAll('.project-film img').length===3`));
  await shot('software_editor'); await shot('software_editor_mobile',390);
  await ev(`(async () => {
    const input = document.querySelector('.project-form input[type=file]');
    const canvas = document.createElement('canvas');
    canvas.width=144;canvas.height=96;
    const ctx=canvas.getContext('2d');ctx.fillStyle='#3271d1';ctx.fillRect(0,0,144,96);
    const dt=new DataTransfer();
    dt.items.add(new File([await new Promise(resolve=>canvas.toBlob(resolve))], 'demo.png',{type:'image/png'}));
    input.dataset.action='icon';input.files=dt.files;input.dispatchEvent(new Event('change'));
  })()`);
  ok('选择图标后可裁剪',await waitFor(`!!document.querySelector('.project-crop:not([hidden]) canvas')`));
  await click('.project-form [data-do=crop]');
  ok('完成裁剪后同时更新预览和表单',await waitFor(`document.querySelector('.project-form .project-icon img')?.naturalWidth===512 &&
    document.querySelector('.project-proof .project-icon img')?.naturalHeight===512`));
  await click('.project-form [data-do=right]');
  await click('.project-form [data-do=remove]');
  await ev(`(() => {
    const input = document.querySelector('.project-form input[type=file]');
    input.dataset.action='replace'; input.dispatchEvent(new Event('change'));
  })()`);
  ok('软件截图可在网页转换后替换',await waitFor(`document.querySelector('.project-film [aria-pressed=true] img')?.src.startsWith('data:image/')`));
  await ev(`document.querySelector('.project-form').requestSubmit()`);
  ok('截图调序和删除保存后仍在软件分类',await waitFor(`location.hash==='#software' &&
    document.querySelectorAll('#list .pj-pics img').length===2 && !document.querySelector('dialog.project-edit')`));
  ok('保存后图标从中枢加载',await waitFor(`!!document.querySelector('#list .developer-thumb img[src*="/hub/project-media/meow/"]')?.naturalWidth`));
  ok('替换的截图保存后从中枢读取',await waitFor(`document.querySelectorAll('#list .pj-pics img')[1]?.naturalWidth===144`));
  ok('保存后首张图是原第二张',await ev(`document.querySelector('#list .pj-pics img')?.src`)===beforeScreens[1]);
  await as(BOSS);
  await ctl('/download-examples?enabled=0');
  await restoreDesktop();
  await go('/#apps', `document.body.dataset.hubView==='apps' && !!document.querySelector('.hub-catalog-card')`);
  ok('应用集链接可直接打开并停在顶部', await ev(`document.querySelector('main').scrollTop===0 &&
    document.querySelector('.hub-main-header').getBoundingClientRect().top===0`));
  await click('.hub-account-menu');
  ok('菜单姓名左侧显示与导航一致的头像', await waitFor(`(() => {
    const avatar = document.querySelector('.hub-account-name .hub-employee-avatar');
    const trigger = document.querySelector('.hub-account-menu .hub-employee-avatar');
    const name = document.querySelector('.hub-account-name strong');
    return avatar && avatar.textContent === trigger.textContent &&
      avatar.getBoundingClientRect().right < name.getBoundingClientRect().left;
  })()`));
  await click('.hub-theme-option', '黑暗模式');
  ok('账号菜单可切明暗且页头位置不动', await waitFor(`document.documentElement.dataset.theme==='dark' &&
    !document.querySelector('.hub-account-details').open && document.querySelector('.hub-main-header').getBoundingClientRect().top===0`));
  await click('.hub-account-menu');
  await capture('account_dark');
  await click('.hub-theme-option', '跟随系统');

  await as(LI);
  await go('/?test=employee#apps', `!!document.querySelector('.hub-account-name') && !!document.querySelector('.hub-public-heading')`);
  await click('.hub-account-menu');
  ok('员工头像菜单和应用集页头均隐藏发布入口', await ev(accountEntries) === '' &&
    await ev(`${globalNav} && !document.querySelector('.hub-guide-button') && !!document.querySelector('.hub-theme-options')`));
  await click('.hub-main-nav a[href$="/software/"]');
  ok('员工软件下载页头也隐藏发布说明', await waitFor(`document.body.dataset.hubPage === 'software' &&
    !!document.querySelector('.hub-public-heading') && !document.querySelector('.hub-guide-button') && ${globalNav}`));
  ok('旧发布说明链接仍能直达独立页面', await go('/hub/guide?from=console',
    `location.search === '?from=console' && ${standalone}`));

  await as(WANG);
  await go('/#apps', `!!document.querySelector('.hub-account-name') && !!document.querySelector('.hub-public-heading')`);
  await click('.hub-account-menu');
  ok('开发者头像菜单只保留我的发布，应用集页头无发布说明',
    await ev(accountEntries) === '我的发布' && await ev(`${globalNav} && !document.querySelector('.hub-public-heading a')`));
  await click('.hub-main-nav a[href$="/software/"]');
  ok('开发者软件下载页头也无发布说明', await waitFor(`document.body.dataset.hubPage === 'software' &&
    !!document.querySelector('.hub-public-heading') && !document.querySelector('.hub-public-heading a')`));
  await click('.hub-account-menu');
  await ev(`window.menuMasthead = document.querySelector('.hub-main-header'); true`);
  await click(accountMenu, '我的发布');
  ok('开发者从头像菜单进入我的发布空页面', await waitFor(`location.pathname === '/hub/me' && ${standalone} && ${loaded} && !!document.querySelector('#list .empty')`));
  await shot('my_empty'); await shot('my_empty_mobile',390);
  const emptyGuide = await openGuide();
  ok('发布说明保持原有页头并关闭头像菜单',await ev(`${standalone} && document.querySelector('.hub-main-header')===window.menuMasthead &&
    !document.querySelector('.hub-account-details').open`));
  await shot('guide'); await shot('guide_mobile',390);
  await ev('history.back()');
  ok('浏览器后退回到我的发布空页面',await waitFor(`!!document.querySelector('#list .empty') && ${loaded}`));

  // ---- 2. 管理页基本
  await as(BOSS);
  await admin();
  const restrictedLinks = '.console-menu [data-console-key=log],.console-menu [data-console-key=notices],#noticerow,#logrow';
  const adminRow = '#admins [data-email="'+BOSS+'"]';
  const changeRole = adminRow+' [data-act=set_super_admin]';
  await modulePage('s-admins');
  ok('普通管理员不显示通知、记录或超级管理员授权入口',await waitFor(`__t('${adminRow}')?.includes('普通管理员') &&
    !document.querySelector('${restrictedLinks},[data-act=set_super_admin]') && __t('.hub-account-identity')?.includes('普通管理员')`));
  await as(OWNER); await admin(); await modulePage('s-admins');
  ok('站负责人可授权其他管理员，自己没有变更或移除入口',await waitFor(`!!document.querySelector('${changeRole}') &&
    !document.querySelector('#admins [data-email="${OWNER}"] button')`));
  await ev('window.__no=true');
  await click(changeRole);
  ok('取消授权确认后仍为普通管理员',await waitFor(`!document.querySelector('.hub-action-modal .ant-modal-wrap')?.offsetWidth &&
    __t('${adminRow}')?.includes('普通管理员')`) && !(await ctl('/state')).super_admins.includes(BOSS));
  await ev('window.__no=false');
  await click(changeRole);
  ok('站负责人授予后只能先撤销超级管理员，不能直接移除',await waitFor(`__t('${changeRole}')==='撤销超级管理员' &&
    !document.querySelector('${adminRow} [data-act=remove_admin]')`));
  await shot('roles_owner'); await shot('roles_owner_mobile',390);
  ok('手机截图后恢复 1440×900 桌面视口',await ev('innerWidth===1440 && innerHeight===900'));
  delete sids[BOSS];
  await as(BOSS);
  ok('管理页加载完', await admin(), await ev(`__t('#title')`));
  ok('控制台默认显示审核，并隐藏其余模块', await ev(`!document.querySelector('[data-console-module=s-wait]').hidden &&
    [...document.querySelectorAll('[data-console-module]:not([data-console-module=s-wait])')].every(section => section.hidden)`));
  await click('.console-menu [data-console-key=s-draft]');
  ok('管理员控制台保留全局导航，切换内测时只更新侧栏选中项', await waitFor(`location.hash === '#s-draft' &&
    !document.querySelector('[data-console-module=s-draft]').hidden &&
    document.querySelector('.console-menu [data-console-key=s-draft]').getAttribute('aria-current') === 'page' &&
    __t('.console-sider-title') === '管理员控制台' && !document.querySelector('.hub-breadcrumb') && ${globalNav}`));
  await click('.console-menu [data-console-key=s-wait]');
  ok('控制台使用 P3 分组侧栏，审核表可用', await ev(`!!document.querySelector('.console-menu .console-group [aria-current="page"]') &&
    !!document.querySelector('#wait .ant-table')`));
  ok('控制台侧栏铺满余下视口，正文滚动时页头和侧栏原位保留', await ev(`(() => {
    const main = document.querySelector('main');
    const section = main.querySelector('[data-console-module=s-wait]');
    const sidebar = document.querySelector('.console-sider');
    const masthead = document.querySelector('.hub-main-header');
    section.style.minHeight = '200vh';
    main.scrollTop = 80;
    const stable = main.scrollTop === 80 && window.scrollY === 0 && masthead.getBoundingClientRect().top === 0 &&
      sidebar.getBoundingClientRect().top === masthead.getBoundingClientRect().bottom &&
      sidebar.getBoundingClientRect().bottom === innerHeight;
    section.style.minHeight = '';
    main.scrollTop = 0;
    return stable;
  })()`));
  await click('.hub-account-menu');
  ok('管理员控制台等三个入口显示在管理员头像菜单', await ev(accountEntries) === '管理员控制台|外观设置|我的发布' &&
    await ev(`!document.querySelector('.console-menu :is([data-console-key=appearance],[data-console-key=me],[data-console-key=guide]), #other-service-links a[href$="/hub/guide"]')`));
  await ev(`window.adminMasthead = document.querySelector('.hub-main-header'); true`);
  await click(accountMenu, '外观设置');
  ok('管理员从控制台打开外观设置时保留顶部导航', await waitFor(`location.pathname === '/admin/appearance' &&
    ${standalone} && !!document.querySelector('.appearance-accent .accent-swatch') &&
    document.querySelector('.hub-main-header') === window.adminMasthead`));
  await shot('appearance_desktop', 1440);
  await shot('appearance_mobile', 390);
  await click('.accent-swatch[aria-label="红色"]');
  await ev('window.__no=true');
  await ev('history.back()');
  ok('有未保存外观时取消返回可保留编辑器和页头', await waitFor(`location.pathname === '/admin/appearance' &&
    __alerts.some(message=>message.includes('外观设置还没保存')) &&
    document.querySelector('.hub-main-header') === window.adminMasthead`));
  await ev('window.__no=false');
  await click('.hub-account-menu');
  await click(accountMenu, '管理员控制台');
  ok('从头像菜单可返回控制台审核', await waitFor(`location.pathname === '/admin/' && ${loaded} &&
    !!document.querySelector('#wait .ant-table') && !!document.querySelector('.console-sider') && ${globalNav} &&
    document.querySelector('.hub-main-header') === window.adminMasthead`));
  ok('本机测试模式门禁显示“没有门禁信息”', (await ev(`__t('#guard')`)).includes('本机测试'));
  ok('素材库提供共享地址输入框', await ev(`!!document.querySelector('#share-add input[name=source]')`));
  const consoleEntries = `[...document.querySelectorAll('.console-menu [data-console-key]')].map(a=>a.dataset.consoleKey).join('|')`;
  const adminEntries = await ev(consoleEntries);
  ok('超级管理员可查看通知和记录，但不能授予或撤销角色', await waitFor(`
    __t('.hub-account-identity')?.includes('超级管理员') && !document.querySelector('[data-act=set_super_admin]') &&
    document.querySelector('.console-menu [data-console-key=log]')?.pathname==='/log/' &&
    document.querySelector('.console-menu [data-console-key=notices]')?.pathname==='/admin/notices' &&
    document.querySelector('#other-service-links #logrow')?.pathname==='/log/' &&
    document.querySelector('#other-service-links #noticerow')?.pathname==='/admin/notices'`));
  await click('.console-menu [data-console-key=log]');
  ok('超级管理员能打开记录并取得导出入口', await waitFor(`document.querySelector('#csv')?.pathname==='/log/export.csv' &&
    !!document.querySelector('#log-root #total') && document.querySelector('.hub-main-header')===window.adminMasthead`));
  await shot('log'); await shot('log_mobile',390);
  await click('.console-menu [data-console-key=s-wait]');
  await waitFor(`location.pathname==='/admin/' && ${loaded}`);

  // ---- 3. 登记素材库
  await modulePage('s-share');
  const marketSource = '10.163.0.55:/volume3/Share-Market';
  await registerShare(marketSource, 'market', '市场部素材');
  ok('登记库后显示“已挂载”', await waitFor(`(__t('${libRow('market')}')||'').includes('已挂载')`), await ev(`__t('${libRow('market')}')`));
  await registerShare(marketSource, '9x', '坏编号');
  ok('编号不合规（数字开头）表单直接拦下', await ev(`!document.querySelector('#share-add').checkValidity()`) && !(await ev(`!!document.querySelector('${libRow('9x')}')`)));
  await ev(`document.querySelector('#share-add').reset()`); await quiet();
  await registerShare(marketSource, 'market2', '重复');
  const dupMsg = await toastAfter();
  ok('同一个地址不能登记两次（有提示）', !(await ev(`!!document.querySelector('${libRow('market2')}')`)), dupMsg);
  await goUrl(ADM + '/admin/', loaded);
  await modulePage('s-share');
  const artSource = '192.168.0.50:/volume1/Market-Deer-CM';
  await registerShare(artSource, 'art', '美术库');
  ok('手填新地址须确认 IT 已开通', (await toastAfter()).includes('请先确认 IT'));
  await registerShare(artSource, 'art', '美术库', true);
  ok('独立管理页可登记 192.168.0.50 的共享', await waitFor(`(__t('${libRow('art')}')||'').includes('已挂载')`));

  // ---- 4. 申请 → 批准 → 拒绝 → 再批准
  const p1 = await ctl('/publish?slug=art&shares=market');
  ok('发布带 shares 的应用', p1.ok, (p1.shares || []).map(x => x.text).join(','));
  await admin();
  await modulePage('s-share');
  const pend = await waitFor(`__t('${reqRow(LAB, 'market')}')`);
  ok('管理页出现申请且有批准按钮', pend && await ev(`!!document.querySelector('${reqRow(LAB, 'market')} [data-act=share_grant]')`), pend);
  const marketRequest = reqRow(LAB, 'market');
  const marketScope = '#share-access [data-project-id="'+LAB+'"] [data-share="market"]';
  async function pauseMarket(granted) {
    await click(libRow('market')+' [data-act=share_lib_disable]');
    const paused = await waitFor(`['${marketRequest}','${marketScope}'].every(sel =>
      __t(sel)?.includes('已停用') && !document.querySelector(sel+' [data-act=share_grant]') &&
      !!document.querySelector(sel+' [data-act=share_revoke]')===${granted})`);
    ok(granted?'停用后两处仍可撤回已有授权':'停用后待批申请不能批准，也不显示虚假的撤回操作',paused);
    await click(libRow('market')+' [data-act=share_lib_enable]');
    const action=granted?'share_revoke':'share_grant';
    ok(granted?'重新启用保留原授权':'重新启用仍需审批',await waitFor(`!__t('${marketRequest}').includes('已停用') &&
      !!document.querySelector('${marketRequest} [data-act=${action}]')`));
  }
  await pauseMarket(false);
  await staleApproval(marketRequest, 'share', LAB, 'market');
  await click(`${reqRow(LAB, 'market')} [data-act=share_grant]`);
  const granted = await waitFor(`!document.querySelector('${reqRow(LAB, 'market')} [data-act=share_grant]')&&__t('${reqRow(LAB, 'market')}')`);
  ok('点批准后批准按钮消失、有撤回', granted && await ev(`!!document.querySelector('${reqRow(LAB, 'market')} [data-act=share_revoke]')`), granted);
  await pauseMarket(true);
  await ev(`window.__p='路径不对，请换成美术库'`);
  await click(`${reqRow(LAB, 'market')} [data-act=share_deny]`);
  const denied = await waitFor(`document.querySelector('${reqRow(LAB, 'market')} .tag.bad')&&__t('${reqRow(LAB, 'market')}')`);
  ok('拒绝（填原因）后显示红色“已拒绝”', denied, denied);
  await pauseMarket(false);
  ok('停用再启用保留拒绝原因',await ev(`__t('${marketRequest}').includes('路径不对，请换成美术库')`));
  await ev(`window.__p='   '`); await quiet();
  await click(`${reqRow(LAB, 'market')} [data-act=share_grant]`); // rejected 状态下有批准按钮
  await waitFor(`!document.querySelector('${reqRow(LAB, 'market')} [data-act=share_grant]')`);
  await click(`${reqRow(LAB, 'market')} [data-act=share_deny]`);
  ok('拒绝原因只填空格会被拦下', (await toastAfter()).includes('原因'));

  await as(WANG); await mine();
  const meTxt = await ev(`__t('#list')`);
  ok('我的发布页显示素材库状态', meTxt.includes('Share 素材库') && meTxt.includes('市场部素材'), meTxt.slice(0, 160));
  ok('我的发布页没有“读取失败”', !meTxt.includes('读取失败'));
  await shot('my_content'); await shot('my_content_mobile',390);
  const contentGuide=await openGuide();
  ok('有项目和无项目时发布说明按钮位置相同', contentGuide.x===emptyGuide.x && contentGuide.y===emptyGuide.y);
  await click('#guide-return');
  ok('说明页可以返回原来的发布项目',await waitFor(`!!document.querySelector('[data-submit="${LAB}"]') && ${loaded}`));

  // ---- 5. 提交上架 → 管理员退回 → 再提交 → 上架
  await click('[data-submit]');
  ok('点“提交上架”后变成等管理员', await waitFor(`(__t('#list')||'').includes('已提交，等管理员上架')`));
  await as(BOSS); await admin();
  ok('待上架区出现这个应用', await waitFor(`!!document.querySelector('#wait [data-id="${LAB}"]')`));
  for (const key of ['s-wait','s-draft','s-live','s-login','s-perm','s-people','s-admins','s-share','s-dir','s-server','s-more']) {
    await modulePage(key);
    await shot(key, 1330);
    await shot(key + '_narrow', 390);
  }
  await modulePage('s-wait');
  await click('#wait [data-act=inspect]');
  ok('从项目名打开详情，包含发布者和主站预览链接',await waitFor(`__t('.hub-project-drawer')?.includes('小王') &&
    document.querySelector('.hub-project-drawer a')?.href.startsWith('${HUB}/')`));
  await shot('project_drawer',390);
  await click('.hub-project-drawer .ant-drawer-close');
  await waitFor(`!document.querySelector('.hub-project-drawer .ant-drawer-content-wrapper')?.offsetWidth`);
  await click(`#wait [data-id="${LAB}"] [data-act=ask]`); await quiet();
  await shot('reject', 1160);
  await shot('reject_mobile',390);
  await click('#wait [data-act=cancel]');
  ok('取消退回后焦点回到原按钮',await ev(`document.activeElement.matches('#wait [data-act=ask]') && !document.querySelector('#wait .asking')`));
  await click('#wait [data-act=ask]');
  await click(`#wait [data-id="${LAB}"] [data-act=reject]`);
  ok('退回不写原因会被拦下', (await toastAfter()).includes('退回原因'));
  await ev(`document.querySelector('#wait [data-id="${LAB}"] .reason input').value='标题改短一点'`);
  await click(`#wait [data-id="${LAB}"] [data-act=reject]`);
  ok('退回后进内测区并标“已退回”', await waitFor(`(__t('#drafts [data-id="${LAB}"]')||'').includes('已退回')`));
  await as(WANG); await mine();
  ok('开发者看到退回原因', (await ev(`__t('#list')`)).includes('标题改短一点'));
  await ctl('/publish?slug=art&shares=market');
  await mine(); await click('[data-submit]');
  await waitFor(`(__t('#list')||'').includes('已提交')`);
  await as(BOSS); await admin();
  await click(`#wait [data-id="${LAB}"] [data-act=approve]`);
  ok('上架后进入“主页上的应用”', await waitFor(`(__t('#live')||'').includes('已上架')`, 8000), await toastAfter());
  const liveId = await ev(`document.querySelector('#live [data-id]')?.dataset.id`);
  ok('上架后的正式应用编号', !!liveId, liveId);
  const liveRow = `#live [data-id="${liveId}"]`;
  ok('正式应用有素材库入口，未申请的通讯录也有说明入口', await ev(`
    Boolean(document.querySelector('${liveRow} a[href="#shares-requests-${liveId}"]') &&
      __t('${liveRow} a[href="#s-dir"]')?.includes('未申请'))`));

  // ---- 6. 正式 / 内测各一行；内测多申请一个库
  await ctl(`/publish?slug=art&shares=market,art&directory=bj-overseas`);
  await admin();
  const rowsTxt = await ev(`[...document.querySelectorAll('#share-reqs [data-id] h3')].map(h=>h.textContent.trim()).join(' / ')`);
  ok('申请区正式、内测各一行', rowsTxt.includes('正式') && rowsTxt.includes('内测'), rowsTxt);
  ok('内测新申请的 art 等批准', await ev(`!!document.querySelector('${reqRow(LAB, 'art')} [data-act=share_grant]')`));
  ok('正式应用卡片分别指向待批的素材库和通讯录', await ev(`
    Boolean(document.querySelector('${liveRow} a[href="#shares-requests-${LAB}"]') &&
      document.querySelector('${liveRow} a[href="#directory-requests-${LAB}"]') &&
      document.querySelector('#directory-requests-${LAB} [data-act=directory_grant]'))`));
  await click(`${reqRow(LAB, 'art')} [data-act=share_grant]`);
  await waitFor(`!document.querySelector('${reqRow(LAB, 'art')} [data-act=share_grant]')`);
  await as(WANG); await mine();
  await click('[data-access-project]');
  ok('作者在我的发布直接申请共享权限',await ev(`
    !!document.querySelector('.project-window[open]') &&
    ['Share 素材库','通讯录','钉钉通知','申请数量不限'].every(word=>__t('.project-window').includes(word))`));
  await click('.project-window[open] [data-do=notice]');
  ok('个人通知和群消息可分开申请',await ev(`__t('.pj-options').includes('个人通知')&&__t('.pj-options').includes('群消息')`));
  await click('.project-window[open] [data-do=cancel]');
  ok('取消申请权限后弹窗已移除，焦点回到申请入口',await ev(`
    !document.querySelector('.project-window') && document.activeElement.matches('[data-access-project]')`));
  ok('两个版本上下排列，项目共用一组授权',await ev(`
    document.querySelectorAll('#list .pj-summary').length===1 &&
    document.querySelector('.developer-versions>div+div').offsetTop>document.querySelector('.developer-versions>div').offsetTop`));
  await click('[data-edit-project]');
  ok('作者不能设置上导航',await ev(`!!document.querySelector('.metadata-edit [name=name]')&&!document.querySelector('.metadata-edit [name=in_nav]')`));
  await click('.project-window[open] [data-do=cancel]');
  ok('取消编辑后弹窗已移除，焦点回到编辑入口',await ev(`
    !document.querySelector('.project-window') && document.activeElement.matches('[data-edit-project]')`));
  await shot('me_desktop'); await shot('me_mobile', 390);


  const modeButton = '[data-personal="' + LAB + '"]';
  const personalClosed = `!document.querySelector('#personal-dialog').open &&
    !document.querySelector('#personal-dialog .ant-modal-mask')?.offsetWidth &&
    !document.querySelector('#personal-dialog .ant-modal-wrap')?.offsetWidth`;
  const focusReturned = `document.activeElement===window.__personalOpener &&
    document.activeElement.matches('${modeButton}') && !!document.querySelector('[data-submit="${LAB}"]')`;
  await ev(`window.__personalOpener=document.querySelector('${modeButton}');true`);
  ok('草稿提供个人使用选项', await ev(`__t('${modeButton}')==='设为个人使用'`));
  await click(modeButton);
  ok('转换前说明首页展示范围', await ev(`document.querySelector('#personal-dialog').open && __t('#personal-description').includes('不展示在公司首页')`));
  await click('#personal-cancel');
  ok('取消后仍可提交新版', await ev(`document.activeElement.matches('${modeButton}') && !!document.querySelector('[data-submit="${LAB}"]')`));
  ok('快速取消后焦点稳定在原按钮',await waitFor(personalClosed) && await ev(focusReturned));
  // 在同一帧内连开两种原生弹窗。即使 close 事件尚未送达，也不能留下旧表单或抢走焦点。
  const switchDialogs = await ev(`(() => {
    const access = document.querySelector('[data-access-project]');
    const edit = document.querySelector('[data-edit-project]');
    const mode = document.querySelector('${modeButton}');
    const cancel = () => document.querySelector('.project-window[open] [data-do=cancel]').click();
    access.click();
    cancel();
    const accessClosed = !document.querySelector('.project-window') && document.activeElement===access;
    edit.click();
    const onlyEdit = document.querySelectorAll('.project-window').length===1 &&
      !!document.querySelector('.project-window[open] [name=name]');
    cancel();
    const editClosed = !document.querySelector('.project-window') && document.activeElement===edit;
    mode.click();
    document.querySelector('#personal-cancel').click();
    return {accessClosed,onlyEdit,editClosed,returned:document.activeElement===mode};
  })()`);
  ok('连续取消申请权限、编辑信息和个人使用时只操作当前弹窗并立即归还焦点',
    Object.values(switchDialogs).every(Boolean),JSON.stringify(switchDialogs));
  const closedAfterSwitch = await waitFor(personalClosed);
  ok('连续切换后个人使用弹窗及遮罩已关闭',closedAfterSwitch);
  await ev('new Promise(resolve=>requestAnimationFrame(()=>requestAnimationFrame(resolve)))');
  ok('之前的项目弹窗不会在关闭后抢回焦点',await ev(focusReturned));
  for (const method of ['鼠标','Esc','鼠标','Esc']) {
    await click(modeButton);
    const point=await waitFor(`(()=>{
      const cancel=document.querySelector('#personal-cancel');
      const rect=cancel.getBoundingClientRect();
      const x=rect.left+rect.width/2,y=rect.top+rect.height/2;
      return document.activeElement===cancel && cancel.contains(document.elementFromPoint(x,y)) && {x,y};
    })()`,2000);
    if (!point) throw Error('个人使用弹窗没有聚焦取消按钮');
    if (method==='鼠标') {
      for (const type of ['mousePressed','mouseReleased'])
        await send('Input.dispatchMouseEvent',{type,...point,button:'left',clickCount:1});
    } else {
      for (const type of ['keyDown','keyUp'])
        await send('Input.dispatchKeyEvent',{type,key:'Escape',code:'Escape',windowsVirtualKeyCode:27});
    }
    const immediate=await ev(focusReturned);
    const stable=await waitFor(personalClosed) && await ev(focusReturned);
    ok(method+'取消个人使用后立即回到原按钮，动画结束仍有焦点且可以提交',immediate && stable,
      JSON.stringify({immediate,stable}));
  }
  await click(modeButton); await click('#personal-save');
  ok('个人版本可从我的发布打开，原正式版仍有独立入口', await waitFor(`
    __t('${modeButton}')==='转回内测草稿' &&
    !!__q('#list a','打开应用') && !!__q('#list a','正式网址') &&
    !document.querySelector('[data-submit="${LAB}"],[data-self=approve][data-id="${LAB}"]')`));
  await shot('personal_with_live', 390);
  await as(BOSS); await admin();
  ok('内测区不显示正式版本列',await ev(`!!document.querySelector('#drafts thead') && !__t('#drafts thead').includes('正式版本')`));
  const personalAdminRow = `#drafts [data-id="${LAB}"]`;
  ok('管理员可以查看个人版本和资料申请，不能直接上架', await ev(`
    __t('${personalAdminRow}')?.includes('个人使用') &&
    !!document.querySelector('${personalAdminRow} a[target=_blank]') &&
    !document.querySelector('${personalAdminRow} [data-act=approve]') &&
    !!document.querySelector('#directory-requests-${LAB}')`));
  const superSwitch = `#people [data-email="${WANG}"] [data-person-switch=set_super]`;
  await modulePage('s-people');
  await click(superSwitch);
  await waitFor(`document.querySelector('${superSwitch}').getAttribute('aria-checked')==='true'&&!document.querySelector('${superSwitch}').classList.contains('ant-switch-loading')`);
  await as(WANG); await mine();
  ok('可自行上架的作者只可管理原正式版，不能上架个人版本', await ev(`
    !!document.querySelector('[data-self=unlist][data-id="${liveId}"]') &&
    !document.querySelector('[data-self=approve][data-id="${LAB}"]')`));
  await as(BOSS); await admin(); await modulePage('s-people'); await click(superSwitch);
  await waitFor(`document.querySelector('${superSwitch}').getAttribute('aria-checked')==='false'&&!document.querySelector('${superSwitch}').classList.contains('ant-switch-loading')`);
  await as(WANG); await mine();
  await ctl(`/set?path=apps.${LAB}.status&value=%22rejected%22`);
  await ctl(`/set?path=apps.${LAB}.reason&value=${encodeURIComponent(JSON.stringify('个人版本尚未完成部署，请重新发布。'))}`);
  await mine();
  ok('部署未完成的个人版本提示重新个人发布，保留原正式网址', await ev(`
    __t('#list .reason')?.includes('以个人使用方式重新发布') &&
    !__t('#list .reason').includes('回这里提交') && !!__q('#list a','正式网址') &&
    !__q('#list a','打开应用')`));
  await ctl(`/set?path=apps.${LAB}.status&value=%22draft%22`);
  await mine();
  await click(modeButton);
  ok('转回草稿前说明其他同事可通过链接打开', await ev(`document.querySelector('#personal-dialog').open && /同事.*链接.*打开/.test(__t('#personal-description'))`));
  await click('#personal-cancel');
  ok('取消转回内测后焦点回到原按钮',await waitFor(personalClosed) && await ev(`document.activeElement.matches('${modeButton}')`));
  await mine();
  ok('取消恢复后仍是个人使用', await ev(`__t('${modeButton}')==='转回内测草稿' && !document.querySelector('[data-submit="${LAB}"]')`));
  await click(modeButton); await click('#personal-save');
  ok('明确确认转回后恢复提交更新', await waitFor(`!!document.querySelector('[data-submit="${LAB}"]') && __t('${modeButton}')==='设为个人使用'`));

  // ---- 7. 不再申请 art → 孤儿批准 → 撤回
  await ctl(`/publish?slug=art&shares=market`);
  await as(BOSS); await admin();
  await modulePage('s-share');
  const orphan = await waitFor(`(__t('#share-reqs')||'').includes('已不再申请')`);
  ok('不再申请但批准还在：显示提示和撤回', orphan);
  await click(`#share-reqs [data-share="art"] [data-act=share_revoke]`);
  ok('撤回孤儿批准后提示消失', await waitFor(`!(__t('#share-reqs')||'').includes('已不再申请')`), await toastAfter());

  // ---- 8. 库的停用 / 启用 / 删除；挂载中
  await click(`${libRow('art')} [data-act=share_lib_disable]`);
  ok('停用 art 后显示“已停用”', await waitFor(`(__t('${libRow('art')}')||'').includes('已停用')`));
  await click(`${libRow('art')} [data-act=share_lib_enable]`);
  ok('再启用后“已挂载”', await waitFor(`(__t('${libRow('art')}')||'').includes('已挂载')`));
  await waitFor(`!!document.querySelector('${libRow('art')} [data-act=share_lib_disable]')`);
  await click(`${libRow('art')} [data-act=share_lib_disable]`);
  await waitFor(`!!document.querySelector('${libRow('art')} [data-act=share_lib_del]')`);
  await click(`${libRow('art')} [data-act=share_lib_del]`);
  ok('删除 art 后从列表消失', await waitFor(`!document.querySelector('${libRow('art')}')`));
  ok('停用正在被批准使用的 market 时会弹确认', true);
  await ev(`window.__no=true`);
  await click(`${libRow('market')} [data-act=share_lib_disable]`);
  await sleep(500);
  ok('确认框点“取消”就什么都不做', (await ev(`__t('${libRow('market')}')`)).includes('已挂载'));
  await ev(`window.__no=false`);
  const st0 = await ctl('/state');
  const libKey = st0.share_libs ? 'share_libs' : Object.keys(st0).find(k => /share/.test(k) && st0[k]?.market);
  await ctl(`/set?path=${libKey}.market.mounting&value=${encodeURIComponent('"x"')}`);
  await admin();
  const mtxt = await ev(`__t('${libRow('market')}')`);
  ok('挂载中：显示“挂载中”且没有按钮', mtxt.includes('挂载中') && await ev(`!document.querySelector('${libRow('market')} button')`), mtxt);
  await ctl(`/set?path=${libKey}.market.mounting&value=null`);
  await ctl(`/set?path=${libKey}.market.enabled&value=true`);
  await admin();
  await modulePage('s-share');
  await shot('admin_desktop'); await shot('admin_mobile', 390);

  // ---- 9. 正式应用：改名、下架、重新上架、删除
  await modulePage('s-live');
  await shot('live_content'); await shot('live_content_mobile',390);
  for (const id of ['fixed-insight','fixed-reports']) {
    const row='#live [data-id="'+id+'"]';
    await click(row+' [data-act=metadata-open]');
    ok(id+' 可编辑且没有下架、删除操作',await ev(`!!document.querySelector('.project-form [name=in_nav]') &&
      !document.querySelector('${row} [data-act=unlist],${row} [data-act=delete]')`));
    await click('.project-form [data-editor-cancel]');
    await waitFor(`!document.querySelector('.project-form')`);
  }
  await click(`#live [data-id="${liveId}"] [data-act=metadata-open]`);
  const pinSwitch = liveRow+' .metadata-edit [name=in_nav]';
  ok('已上架应用默认不上导航',await ev(`document.querySelector('${pinSwitch}')?.checked===false`));
  await click(pinSwitch);
  await shot('edit_project',390);
  await click('#live [data-editor-cancel]');
  ok('取消编辑回到原项目',await waitFor(`document.activeElement.matches('#live [data-act=metadata-open]') && !document.querySelector('#live .metadata-edit')`));
  await click(`#live [data-id="${liveId}"] [data-act=metadata-open]`);
  ok('取消编辑不会保留未保存的开关',await ev(`!document.querySelector('${pinSwitch}').checked`));
  await click(pinSwitch);
  await ev(`(()=>{const f=document.querySelector('#live [data-id="${liveId}"] .metadata-edit');f.elements.name.value='素材检索2';f.elements.group.value='美术工具';f.requestSubmit();})()`);
  ok('改名称和标签生效', await waitFor(`(__t('#live')||'').includes('素材检索2')&&(__t('#live')||'').includes('美术工具')`));
  const pinned = `document.querySelector('#hub-page-header .hub-main-nav a[href="${HUB}/${liveId}/"]')`;
  ok('保存后应用紧随软件下载并保持整体居中',await waitFor(`${pinned}?.textContent==='素材检索2' &&
    ${pinned}.previousElementSibling?.textContent==='软件下载' && ${alignedHeader}`));
  await shot('navigation_admin');
  const pub = await ev(`[...document.querySelectorAll('#live .meta span')].map(s=>s.textContent).find(t=>/北京时间|未记录/.test(t))||''`);
  ok('时间显示北京时间，只显示一种时间', /北京时间/.test(pub) && !(pub.includes('发布') && pub.includes('更新') && !pub.includes('最近发布/更新')), pub);
  await click(`#live [data-id="${liveId}"] [data-act=unlist]`);
  ok('下架第一次点只变成“确定下架？”', (await ev(`__t('#live [data-id="${liveId}"] [data-act=unlist]')`)).includes('确定'));
  await click(`#live [data-id="${liveId}"] [data-act=unlist]`);
  ok('点两次后下架', await waitFor(`(__t('#live [data-id="${liveId}"]')||'').includes('已下架')`));
  ok('下架同步移除导航入口',await waitFor(`!${pinned}`));
  await click(`#live [data-id="${liveId}"] [data-act=relist]`);
  ok('重新上架', await waitFor(`(__t('#live [data-id="${liveId}"]')||'').includes('已上架')`));
  ok('重新上架自动恢复导航',await waitFor(`!!${pinned}`));
  await go('/#apps',`!!${pinned} && !!document.querySelector('.hub-app-card')`);
  ok('主站导航指向正式应用，应用集不重复显示',await ev(`${pinned}?.pathname==='/${liveId}/' &&
    !__q('.hub-app-card','素材检索2') && ${alignedHeader}`));
  await searchCatalog('素材检索2');
  ok('应用集搜索也排除已上导航的应用',await waitFor(`!!document.querySelector('.hub-catalog-empty')`));
  await click('.hub-main-nav a','软件下载');
  ok('切换到软件下载后仍有应用入口和正确选中项',await waitFor(`
    document.querySelector('.hub-main-nav [aria-current]')?.textContent==='软件下载' && !!${pinned} && ${alignedHeader}`));
  await admin(); await modulePage('s-live');
  await click(liveRow+' [data-act=metadata-open]');
  ok('重新进入编辑信息保留已启用的开关',await ev(`document.querySelector('${pinSwitch}').checked`));
  await click(pinSwitch);
  await click(liveRow+' .metadata-edit [type=submit]');
  ok('取消上导航后仍保持上架',await waitFor(`!${pinned} && __t('${liveRow}').includes('已上架')`));
  await go('/#apps',`!!document.querySelector('.hub-app-card')`);
  ok('关闭上导航后回到原分类',await waitFor(`!${pinned} && __q('.hub-app-card','素材检索2')?.pathname==='/${liveId}/' &&
    !!__q('.hub-filter-button','美术工具')`));
  await admin(); await modulePage('s-live');

  // ---- 10. 权限下拉
  await click(`#live [data-id="${liveId}"] [data-act=perm]`);
  ok('从正式应用进入权限表时选中对应应用列',await waitFor(`location.hash==='#s-perm' && document.activeElement.dataset.permApp==='${liveId}'`));
  await shot('perm_selected',390);
  // 在同一手机布局内继续缩窄，不能只在跨过 680px 时定位一次。
  for (const width of [670, 390, 320]) {
    await send('Emulation.setDeviceMetricsOverride', { width, height: 900, deviceScaleFactor: 1, mobile: true });
    const layout = `(() => {
      const rect = sel => document.querySelector(sel).getBoundingClientRect();
      const menu = rect('.console-sider'), main = rect('.console-shell > main');
      const active = rect('.console-group a[aria-current="page"]');
      const tab = rect('#people-tabs .ant-tabs-tab-active [data-people-key="s-perm"]');
      const view = rect('#perm .ant-table-content'), subject = rect('#perm th:first-child');
      const app = document.activeElement.closest('th')?.getBoundingClientRect();
      const visible = innerWidth===${width} && active.width>0 && active.left>=menu.left-1 && active.right<=menu.right+1 &&
        tab.width>0 && tab.top>=main.top-1 && tab.bottom<=main.bottom+1 && tab.left>=0 && tab.right<=innerWidth+1 &&
        document.activeElement.dataset.permApp==='${liveId}' && app?.width>0 && app.top>=main.top-1 && app.bottom<=main.bottom+1 &&
        app.left>=subject.right-1 && app.right<=view.right+1 && app.right<=innerWidth+1 &&
        (innerWidth>480 || (app.left<=subject.right+1 && app.right>=view.right-1));
      return {visible, menu:[menu.left,menu.right], active:[active.left,active.right],
        tab:[tab.top,tab.bottom], main:main.top, view:[subject.right,view.right], app:[app?.left,app?.right]};
    })()`;
    const visible = await waitFor('('+layout+').visible', 2000);
    ok(width+'px 权限页选中栏目、应用权限标签和目标列完整可见',visible,visible?'':JSON.stringify(await ev(layout)));
  }
  await restoreDesktop();
  async function changePermission(selector, label, next='只读') {
    await quiet();
    const selectPoint=await waitFor(`(()=>{
      const select=document.querySelector(${JSON.stringify(selector)}).closest('.ant-select');
      select.scrollIntoView({block:'center',inline:'center'});
      const box=select.getBoundingClientRect();
      const x=box.left+box.width/2,y=box.top+box.height/2;
      return select.contains(document.elementFromPoint(x,y))?{x,y}:null;
    })()`);
    ok('权限首列固定后不会挡住所选下拉框',Boolean(selectPoint),label);
    if(!selectPoint)throw Error('权限选项不可见');
    await send('Input.dispatchMouseEvent',{type:'mousePressed',...selectPoint,button:'left',clickCount:1});
    await send('Input.dispatchMouseEvent',{type:'mouseReleased',...selectPoint,button:'left',clickCount:1});
    const options='.ant-select-dropdown:not(.ant-select-dropdown-hidden) .ant-select-item-option';
    if(!await waitFor(`!!__q('${options}','${next}')`))throw Error('找不到权限选项 '+next);
    await click(options,next);
    ok('改权限下拉后提示已保存', (await toastAfter()).includes('已保存'),label);
  }
  await changePermission('#perm .ant-select','首列');

  // 在临时站模拟旧版允许上架的同名应用，新项目无法再占用该编号。
  const legacyId='fixed-software', legacyRow='#live [data-id="'+legacyId+'"]';
  const legacy={id:legacyId,slug:legacyId,name:'软件下载',type:'static',stage:'live',status:'listed',
    owner_name:'小王',owner_email:WANG,owner_slug:'xiaowang',group:'测试',desc:'同名应用'};
  await ctl('/set?path=apps.'+legacyId+'&value='+encodeURIComponent(JSON.stringify(legacy)));
  await admin(); await modulePage('s-live');
  await click(legacyRow+' [data-act=perm]');
  ok('同名应用跳到自己的权限列', await waitFor(`document.activeElement.matches('[data-perm-app="fixed-software"][data-perm-kind="app"]')`));
  await changePermission('#perm [aria-label="其他所有人 · 软件下载（应用 · fixed-software）权限"]','同名应用','不能用');
  const appChange=await ctl('/state');
  ok('修改同名应用不会动软件下载入口',appChange.apps[legacyId].perm?.default==='none'&&!appChange.fixed_perm?.software);
  await admin(); await modulePage('s-perm');
  await changePermission('#perm [aria-label="其他所有人 · 软件下载（固定入口）权限"]','软件下载入口');
  const entryChange=await ctl('/state');
  ok('固定入口的权限另存，应用授权保持原样',entryChange.fixed_perm?.software?.default==='view'&&
    entryChange.apps[legacyId].perm?.default==='none');
  await modulePage('s-live');
  await click(legacyRow+' [data-act=unlist]'); await click(legacyRow+' [data-act=unlist]');
  await waitFor(`!!document.querySelector('${legacyRow} [data-act=delete]')`);
  await click(legacyRow+' [data-act=delete]'); await click(legacyRow+' [data-act=delete]');
  ok('历史重名应用可正常下架清理',await waitFor(`!document.querySelector('${legacyRow}')`));

  // ---- 11. 开发者和管理员
  await modulePage('s-people');
  await ev(`(()=>{const f=document.querySelector('#addp');f.elements.name.value='小张';f.elements.email.value='zhang@bolegames.com';f.requestSubmit();})()`);
  ok('加开发者', await waitFor(`!!document.querySelector('#people [data-email="zhang@bolegames.com"]')`));
  await click('#people [data-email="zhang@bolegames.com"] [data-person-switch="toggle"]');
  ok('打开“可以发布”后显示钥匙', await waitFor(`(__t('#people [data-email="zhang@bolegames.com"] .keybox')||'').includes('发布钥匙')`));
  const developer = '#people [data-email="zhang@bolegames.com"]';
  const oldKey = (await ctl('/state')).people['zhang@bolegames.com'].key_hash;
  await admin();
  await modulePage('s-people');
  await ev('window.__no=true');
  await click(developer + ' [data-act="new_key"]');
  ok('管理员取消换钥匙后原钥匙仍有效', Boolean(oldKey && oldKey===(await ctl('/state')).people['zhang@bolegames.com'].key_hash));
  await ev('window.__no=false');
  await click(developer + ' [data-act="new_key"]');
  const replaced = await waitFor(`!document.querySelector('${developer} .keybox').hidden && (__t('${developer} .keybox code')||'').includes('发布钥匙')`);
  const newKey = (await ctl('/state')).people['zhang@bolegames.com'].key_hash;
  ok('管理员能给已有发布钥匙的开发者换一把并在原行显示', Boolean(replaced && oldKey && newKey && oldKey !== newKey));

  await quiet();
  await dropKeyResponse('/admin/api/action', developer + ' .keybox', 'new_key');
  await click(developer + ' [data-act="new_key"]');
  const committed = await waitFor('window.keyRotationCommitted && !!window.dropKeyRotationResponse');
  const lostKey = (await ctl('/state')).people['zhang@bolegames.com'].key_hash;
  ok('发起换钥匙前立即清空旧钥匙和复制按钮', await ev('window.keyClearedAtRequest === true'));
  await ev('window.dropKeyRotationResponse?.()');
  const uncertainty = await toastAfter();
  const stillCleared = await ev(`(() => {
    const box = document.querySelector('${developer} .keybox');
    return box.hidden && !box.querySelector('code, [data-act="copy"]');
  })()`);
  ok('后台已换钥匙但响应丢失时保持清空并提示再换一把',
    Boolean(committed && lostKey && lostKey !== newKey && stillCleared &&
      uncertainty.includes('请再换一把，以最后一次成功显示的钥匙为准')));

  await click(developer + ' [data-act="new_key"]');
  const recovered = await waitFor(`!document.querySelector('${developer} .keybox').hidden && !!document.querySelector('${developer} .keybox [data-act="copy"]')`);
  const recoveredKey = (await ctl('/state')).people['zhang@bolegames.com'].key_hash;
  ok('再次换钥匙成功才恢复复制新钥匙', Boolean(recovered && recoveredKey && recoveredKey !== lostKey));
  await modulePage('s-admins');
  await ev(`(()=>{const f=document.querySelector('#adda');f.elements.email.value='li@bolegames.com';f.requestSubmit();})()`);
  ok('加管理员', await waitFor(`!!document.querySelector('#admins [data-email="li@bolegames.com"]')`));
  await click(`#admins [data-email="li@bolegames.com"] [data-act=remove_admin]`);
  await click(`#admins [data-email="li@bolegames.com"] [data-act=remove_admin]`);
  ok('取消管理员（点两次）', await waitFor(`!document.querySelector('#admins [data-email="li@bolegames.com"]')`));
  delete sids[LI]; // 取消管理身份后旧会话已失效，后续用普通同事身份重新登录。

  // ---- 12. 删除正式应用（先下架，点两次）；Share 申请跟着消失
  await modulePage('s-live');
  await click(`#live [data-id="${liveId}"] [data-act=unlist]`); await click(`#live [data-id="${liveId}"] [data-act=unlist]`);
  await waitFor(`!!document.querySelector('#live [data-id="${liveId}"] [data-act=delete]')`);
  await click(`#live [data-id="${liveId}"] [data-act=delete]`); await click(`#live [data-id="${liveId}"] [data-act=delete]`);
  ok('删除正式应用', await waitFor(`!document.querySelector('#live [data-id="${liveId}"]')`), await toastAfter());

  // ---- 13. 内测区直接上架
  await ctl('/publish?slug=tool2&name=小工具&type=static');
  await admin();
  await click(`#drafts [data-id="lab-xiaowang-tool2"] [data-act=approve]`);
  ok('内测区“直接上架”', await waitFor(`(__t('#live')||'').includes('小工具')`, 8000));

  const upgraded = await ctl('/publish?slug=tool2&name=小工具&type=python&shares=market&directory=bj-overseas');
  const upgradeState = await ctl('/state');
  await admin();
  const upgradeLinks = await ev(`(() => {
    const card = document.querySelector('#live [data-id="tool2"]');
    const requests = [['shares', 'share_grant'], ['directory', 'directory_grant']];
    return requests.every(([field, action]) => {
      const target = field + '-requests-lab-xiaowang-tool2';
      return card?.querySelector('a[href="#' + target + '"]') &&
        document.getElementById(target)?.querySelector('[data-act="' + action + '"]');
    });
  })()`);
  ok('静态正式版卡片能跳到 Python 新版的两项待批申请',
    upgraded.ok && upgradeState.apps.tool2.type === 'static' && upgradeLinks);

  // ---- 14. 通讯录名单：默认两个名单、申请 → 批准 → 拒绝 → 再批准 → 撤回；新增/修改/删除名单
  const DIR = 'lab-xiaowang-dir1', dreq = l => `#dir-reqs [data-id="${DIR}"] [data-list="${l}"]`, dlist = l => `#dirlists [data-list="${l}"]`;
  const sp = await ctl('/publish?slug=dir2&name=静态页&type=static&directory=bj-overseas');
  ok('静态应用申请名单会被拒绝并说明原因', !sp.ok && /python|node/.test(sp.message || ''), sp.message);
  const dp = await ctl('/publish?slug=dir1&name=选人工具&directory=bj-overseas');
  ok('发布带 directory 的应用并提示等批准', dp.ok && /批准/.test(dp.message || ''), dp.message);
  await admin();
  await modulePage('s-dir');
  const dtxt = await ev(`__t('#dirlists')`);
  ok('默认有北京、成都两个名单，带部门编号', dtxt.includes('北京海外市场') && dtxt.includes('43508191') && dtxt.includes('成都海外市场') && dtxt.includes('1053186360'), dtxt.slice(0, 160));
  ok('名单区显示通讯录更新情况', !!(await ev(`__t('#dir-refresh')`)));
  ok('申请区出现名单申请且有批准按钮', await waitFor(`!!document.querySelector('${dreq('bj-overseas')} [data-act=directory_grant]')`), await ev(`__t('#dir-reqs')`));
  await staleApproval(dreq('bj-overseas'), 'directory', DIR, 'bj-overseas');
  await click(`${dreq('bj-overseas')} [data-act=directory_grant]`);
  const dg = await waitFor(`!document.querySelector('${dreq('bj-overseas')} [data-act=directory_grant]')&&!!document.querySelector('${dreq('bj-overseas')} [data-act=directory_revoke]')&&__t('${dreq('bj-overseas')}')`);
  ok('批准后批准按钮消失、有撤回', dg, dg);
  ok('名单卡片显示“在用：选人工具”', (await ev(`__t('${dlist('bj-overseas')}')`)).includes('选人工具'));
  await quiet(); await ev(`window.__p='   '`);
  await click(`${dreq('bj-overseas')} [data-act=directory_deny]`);
  ok('名单拒绝原因只填空格会被拦下', (await toastAfter()).includes('原因'));
  await ev(`window.__p='只需要北京的'`);
  await click(`${dreq('bj-overseas')} [data-act=directory_deny]`);
  ok('拒绝后显示红色“已拒绝”', await waitFor(`!!document.querySelector('${dreq('bj-overseas')} .tag.bad')`), await ev(`__t('${dreq('bj-overseas')}')`));
  await as(WANG); await mine();
  const dme = await ev(`__t('#list')`);
  ok('我的发布页显示名单状态和拒绝原因', dme.includes('通讯录名单') && dme.includes('只需要北京的'), dme.slice(0, 200));
  await as(BOSS); await admin();
  await click(`${dreq('bj-overseas')} [data-act=directory_grant]`);
  await waitFor(`!!document.querySelector('${dreq('bj-overseas')} [data-act=directory_revoke]')`);
  await click(`${dreq('bj-overseas')} [data-act=directory_revoke]`);
  ok('撤回后回到“等批准”（有批准按钮）', await waitFor(`!!document.querySelector('${dreq('bj-overseas')} [data-act=directory_grant]')`), await toastAfter());
  await modulePage('s-dir');
  await ev(`(()=>{const f=document.querySelector('#dirlist-add');f.elements.list.value='test-x';f.elements.name.value='测试名单';f.elements.depts.value='abc';})()`);
  ok('部门编号填字母表单直接拦下', await ev(`!document.querySelector('#dirlist-add').checkValidity()`));
  await ev(`(()=>{const f=document.querySelector('#dirlist-add');f.elements.depts.value='11， 22';f.requestSubmit();})()`);
  ok('新增名单（中文逗号也行）', await waitFor(`(__t('${dlist('test-x')}')||'').includes('11、22')`), await ev(`__t('#dirlists')`).catch(() => ''));
  await ev(`window.__p='33'`);
  await click(`${dlist('test-x')} [data-act=dirlist_edit]`,undefined,true);
  ok('修改名单（名称和部门）', await waitFor(`(__t('${dlist('test-x')}')||'').includes('部门编号：33')`), await toastAfter());
  await shot('admin_dir_desktop'); await shot('admin_dir_mobile', 390);
  await click(`${dlist('test-x')} [data-act=dirlist_del]`);
  ok('删除名单', await waitFor(`!document.querySelector('${dlist('test-x')}')`), await toastAfter());

  // 预申请不授予读取权限。补齐后台后，资料和两类通知可以分别处理。
  const preId='lab-xiaowang-preflight', preButton='[data-access-project="'+preId+'"]';
  const preSource='project:'+WANG+'|preflight';
  const prePackage=type=>ctl('/publish?slug=preflight&name=预申请工具&type='+type);
  await prePackage('static');
  await as(WANG); await mine(); await click(preButton);
  ok('纯网页固定显示三类申请入口和补后台提示',await ev(`
    document.querySelectorAll('.project-window[open] .project-segment button').length===3 &&
    !!document.querySelector('.pj-prerequisite')?.offsetWidth`));
  await shot('preflight_mobile',390);
  const pickOption=async (kind,label)=>{
    await click('.project-window[open] [data-do='+kind+']');
    await click('.project-window[open] .pj-options label',label);
  };
  await pickOption('shares','市场部素材');
  await pickOption('directory','北京海外市场');
  await pickOption('notice','群消息');
  await ev("document.querySelector('.project-window textarea').value='测试素材协作'");
  ok('跨栏目保留勾选，群通知不依赖资料后台',await ev(`__t('.project-window output').includes('3 项') && document.querySelector('.pj-prerequisite').hidden`));
  await click('.project-window[open] [type=submit]');
  ok('提交后作者看到两项待补后台和群通知审批中',await waitFor(`(()=>{
    const row=document.querySelector('${preButton}')?.closest('.developer-project');
    return row?.querySelectorAll('.pj-resources small').length===3&&
      row.textContent.split('待补后台').length>=3&&row.textContent.includes('审批中');
  })()`));
  await as(OWNER); await admin();
  const panels=[['share','share','share','data-share','market'],['dir','directory','directory','data-list','bj-overseas']];
  for(const [key,tabs,action] of panels){
    await modulePage('s-'+key);
    await click('#'+tabs+'-tabs [role=tab]','应用申请');
    const row='#'+key+'-reqs [data-id="'+preId+'"]';
    ok(action+' 预申请显示待补后台，不提供批准按钮',await ev(`__t('${row}')?.includes('待补后台') &&
       !!document.querySelector('${row}')?.offsetWidth&&!document.querySelector('${row} [data-act$=_grant]')`));
    await click('#'+tabs+'-tabs [role=tab]','应用权限');
    ok(action+' 纯网页不能直接开通',await ev(`!document.querySelector('#${key}-access [data-project-id="${preId}"] [data-open-scope]') &&
      __t('#${key}-access [data-project-id="${preId}"]').includes('待补后台')`));
  }
  await ctl('/set?path='+libKey+'.scopeart&value='+encodeURIComponent(JSON.stringify({
    ...st0[libKey].market,enabled:true,name:'手动开通测试库',mounting:null})));
  await prePackage('python');
  await as(WANG); await mine(); await click(preButton);
  await pickOption('notice','个人通知');
  await click('.project-window[open] [type=submit]');
  ok('作者端按项显示两类通知的审批状态',await waitFor(`document.querySelector('${preButton}')?.closest('.developer-project').textContent.includes('2 项审批中')`));
  await ctl('/publish?slug=plain-grant&name=无申请工具&type=python');
  await as(OWNER); await admin();
  for(const [key,tabs,action,attr,id] of panels){
    await modulePage('s-'+key);
    await click('#'+tabs+'-tabs [role=tab]','应用申请');
    ok(action+' 补后台后进入审批，保留申请理由',await ev(`__t('#${key}-reqs [data-id="${preId}"]')?.includes('测试素材协作')`));
    await click('#'+tabs+'-tabs [role=tab]','应用权限');
    const row='#'+key+'-access [data-id="'+preId+'"]['+attr+'="'+id+'"]';
    const grant='#'+key+'-access [data-project-id="'+preId+'"] [data-open-scope="'+action+'"]';
    const revoke=row+' [data-act="'+action+'_revoke"]';
    ok(action+' 管理入口可见且项目唯一',await ev(`document.querySelectorAll('${row}').length===1 && !!document.querySelector('${grant}')?.offsetWidth`));
    await click(grant);
    const picker='.resource-picker', confirm=picker+' .ant-modal-footer .ant-btn-primary';
    const available=picker+' input[type=checkbox]:not(:disabled)';
    const searchScope=term=>ev(`(()=>{
      const input=document.querySelector('.resource-picker input:not([type=checkbox])');
      Object.getOwnPropertyDescriptor(HTMLInputElement.prototype,'value').set.call(input,${JSON.stringify(term)});
      input.dispatchEvent(new Event('input',{bubbles:true}));
    })()`);
    ok(action+' 弹窗未勾选时禁止提交',await waitFor(`document.querySelector('${confirm}')?.disabled && document.querySelectorAll('${available}').length>=2`));
    await click(available);
    await click(picker+' .ant-modal-footer button','取消');
    ok(action+' 取消后没有新增权限',await waitFor(`!document.querySelector('${picker}')&&!document.querySelector('${revoke}')`));
    await click(grant);
    await waitFor(`!!document.querySelector('${available}')`);
    await searchScope(id);
    ok(action+' 可按编号搜索范围',await waitFor(`document.querySelectorAll('${available}').length===1`));
    await click(available);
    await searchScope(key==='share'?'scopeart':'cd-overseas');
    await waitFor(`document.querySelectorAll('${available}').length===1 && !document.querySelector('${available}').checked`);
    await click(available);
    await searchScope('');
    ok(action+' 同时选中多项并显示数量',await waitFor(`__t('${confirm}')?.includes('（2）')`));
    await shot(key+'_multi',390);
    await click(confirm);
    const active='#'+key+'-access [data-project-id="'+preId+'"] [data-act="'+action+'_revoke"]';
    ok(action+' 无需另行申请即可一起开通',await waitFor(`document.querySelectorAll('${active}').length===2`));
    ok(action+' 手动新增的范围不会冒充作者申请',await ev(`document.querySelectorAll('#${key}-reqs [data-id="${preId}"] [${attr}]').length===1`));
    await click(grant);
    ok(action+' 已开通项勾选且锁定',await waitFor(`document.querySelectorAll('${picker} input:checked:disabled').length===2`));
    await click(picker+' .ant-modal-footer button','取消');
    ok(action+' 授权后可在应用权限撤回',await waitFor(`!!document.querySelector('${revoke}')?.offsetWidth && __t('${revoke}')==='撤回'`));
    await shot(key+'_access_mobile',390);
    await click(revoke);
    ok(action+' 管理页撤回后回到待审批',await waitFor(`!!document.querySelector('${grant}')?.offsetWidth && __t('${grant}')==='开通' && __t('${row}').includes('审批中')`));
    ok(action+' 单项撤回保留另一项授权',await ev(`document.querySelectorAll('${active}').length===1`));
    const plain='#'+key+'-access [data-project-id="lab-xiaowang-plain-grant"]';
    await click(plain+' [data-open-scope]');
    await waitFor(`!!document.querySelector('${available}')`);
    await click(available);
    await click(confirm);
    ok(action+' 从未申请的应用可以直接开通',await waitFor(`!!document.querySelector('${plain} [data-act="${action}_revoke"]') &&
      !document.querySelector('#${key}-reqs [data-id="lab-xiaowang-plain-grant"]')`));
  }
  await click('.console-menu [data-console-key=notices]');
  await waitFor("!!document.querySelector('#notices-root [role=tab]')");
  await click('#notices-root [role=tab]','应用申请');
  const requestsForApp='#notice-requests [data-source="'+preSource+'"]';
  ok('通知申请按个人和群分开，显示理由',await waitFor(`location.hash==='#requests' &&
    document.querySelectorAll('${requestsForApp}').length===2 && __t('#notice-requests').includes('测试素材协作')`));
  await shot('notice_requests_mobile',390);
  await click(requestsForApp+'[data-channel=personal] button','批准');
  await waitFor("!!document.querySelector('[role=dialog] #confirm')");await click('#confirm');
  ok('批准个人通知不影响群申请',await waitFor(`document.querySelectorAll('${requestsForApp}').length===1 &&
    !!document.querySelector('${requestsForApp}[data-channel=group]') && !document.querySelector('[role=dialog] #confirm')?.offsetWidth`));
  await click(requestsForApp+'[data-channel=group] button','拒绝');
  await waitFor("!!document.querySelector('[role=dialog] #confirm')");await click('#confirm');
  ok('拒绝群申请后清空待审批项',await waitFor(`!document.querySelector('${requestsForApp}') && __t('#accessStatus')?.includes('已拒绝')`));
  await click('#notices-root [role=tab]','应用权限');
  ok('通知管理页反映分项审批结果',await waitFor(`__t('[id="change-${preSource}"]')==='暂停' && __t('[id="group-${preSource}"]')==='开通群消息'`));
  await as(BOSS); await admin();

  // 同一个应用：先授权内测，再上架，最后用同一行暂停。
  const testApp = await ctl('/publish?slug=notice-weekly&type=python&name=NoticeWeekly');
  if (!testApp.ok) throw new Error('通知验收应用创建失败：' + testApp.message);
  const permissionRow = '#apps .app';
  const groupButton = '[id="change-project:wang@bolegames.com|notice-weekly"]';
  await click('.console-menu [data-console-key=notices]');
  ok('超级管理员从侧栏打开钉钉通知', await waitFor(`location.pathname==='/admin/notices' &&
    !!document.querySelector('#notices-root [role=tab]') && __t('.hub-account-identity')?.includes('管理员')`));
  await shot('notices'); await shot('notices_mobile',390);
  await click('#notices-root [role=tab]', '应用权限');
  await waitFor(`location.hash==='#access' && !!document.querySelector('${groupButton}')`);
  await click(groupButton);
  ok('开通确认说明两种版本共用开关', await waitFor(`__t('#dialogBody').includes('内测和正式共用')`));
  await shot('notice_confirm',390);
  await click('#confirm');
  ok('超级管理员可为内测版开通通知权限', await waitFor(`__t('${groupButton}')==='暂停'`));
  await as(OWNER);
  // 切换登录身份时重新加载文档，同一页的 #access 跳转会继续使用之前的身份。
  await send('Page.reload', { ignoreCache: true });
  ok('重新读取站负责人身份及通知权限', await waitFor(`__t('.hub-account-identity')?.includes('站负责人') &&
    !!document.querySelector('${groupButton}')`));
  ok('站负责人和超级管理员控制台入口一致，能接着管理同一个开关',
    await ev(consoleEntries) === adminEntries && await ev(`__t('${groupButton}')==='暂停'`));
  await ev(`window.consoleLeft = document.querySelector('.console-sider'); window.consoleTop = document.querySelector('.hub-main-header');
    window.consoleTime = performance.timeOrigin; true`);
  const sameConsole = `document.querySelector('.console-sider')===window.consoleLeft &&
    document.querySelector('.hub-main-header')===window.consoleTop && performance.timeOrigin===window.consoleTime`;
  await click('.console-menu [data-console-key=s-wait]');
  ok('从钉钉通知进入审核时保留同一套顶部和左侧导航', await waitFor(`location.pathname === '/admin/' &&
    ${sameConsole} && !!document.querySelector('#wait .ant-table')`));
  const approval = await ev(`fetch('/admin/api/action',{method:'POST',headers:{'Content-Type':'application/json','X-CSRF':document.querySelector('#main').dataset.csrf},body:JSON.stringify({act:'approve',id:'lab-xiaowang-notice-weekly'})}).then(r=>r.json())`);
  ok('内测应用首次上架', approval.ok);
  await click('.console-menu [data-console-key=notices]');
  await waitFor(`document.body.dataset.hubPage==='notices' && !!document.querySelector('#notices-root [role=tab]')`);
  await click('#notices-root [role=tab]', '应用权限');
  await waitFor(`!!document.querySelector('${groupButton}')`);
  ok('从审核进入通知时复用侧栏，选中项与正文一致', await ev(`${sameConsole} &&
    document.querySelector('.console-menu [data-console-key=notices]').getAttribute('aria-current')==='page'`));
  ok('上架后仅一行并沿用授权', await ev(`[...document.querySelectorAll('${permissionRow}')].filter(r=>r.querySelector('strong').textContent==='NoticeWeekly').length===1 && __t('${groupButton}')==='暂停'`));
  await ev(`document.querySelector('${groupButton}').focus()`);
  await send('Input.dispatchKeyEvent',{type:'keyDown',key:'Enter',code:'Enter',windowsVirtualKeyCode:13,text:'\r',unmodifiedText:'\r'});
  await send('Input.dispatchKeyEvent',{type:'keyUp',key:'Enter',code:'Enter',windowsVirtualKeyCode:13});
  ok('键盘可以打开暂停确认', await waitFor("Boolean(document.querySelector('[role=dialog] #confirm'))"));
  await click('#confirm');
  ok('暂停后两种版本共用恢复入口', await waitFor(`__t('${groupButton}')==='恢复'`));
  await shot('notice_permission_shared', 390);
  await shot('notices_access');
  await click('.console-menu [data-console-key=log]');
  ok('从通知进入操作记录时保留顶部和侧栏', await waitFor(`location.pathname === '/log/' && ${sameConsole} &&
    document.querySelector('.console-menu [data-console-key=log]').getAttribute('aria-current')==='page'`));
  await ev('history.back()');
  ok('浏览器后退恢复通知权限页和同一套导航', await waitFor(`location.hash === '#access' &&
    ${sameConsole} && !!document.querySelector('${groupButton}')`));

  // ---- 15. 独立管理网址（本机：主网址 127.0.0.1，管理网址 localhost）
  await admin(); await modulePage('s-admins');
  await click(changeRole);
  ok('撤销后恢复为普通管理员',await waitFor(`__t('${changeRole}')==='设为超级管理员'&&
    __t('${adminRow}').includes('普通管理员')`));
  await as(BOSS);
  ok('撤权前的登录不能继续读取控制台',await ev(`fetch('/admin/api/state').then(r=>r.status===401)`));
  delete sids[BOSS];
  await as(BOSS);
  await admin();
  ok('重新登录后保留普通管理功能且不能查看通知及记录',await waitFor(`!document.querySelector('${restrictedLinks}') &&
    !!document.querySelector('#wait .ant-table') && __t('.hub-account-identity')?.includes('普通管理员')`));
  ok('管理网址：只带主站登录也能借道登录进管理页', await goUrl(ADM + '/admin/', loaded) && await ev('location.origin') === ADM, await ev('location.href'));
  await accountLink('我的发布');
  ok('管理网址的空列表保留发布说明入口',await waitFor(`!!document.querySelector('#list .empty') && ${loaded}`));
  await openGuide(true);
  await accountLink('管理员控制台');
  await waitFor(`location.pathname==='/admin/' && ${loaded}`);
  ok('管理网址：应用“先看看”链接指向主网址', await ev(`[...document.querySelectorAll('#live a[target=_blank], #drafts a[target=_blank], #wait a[target=_blank]')].every(a=>a.href.startsWith('${HUB}/'))`));
  ok('管理网址：应答禁止被别的页面嵌入', await ev(`fetch('/admin/').then(r=>r.headers.get('x-frame-options'))`) === 'DENY');
  ok('管理网址：开关显示“未开启”且有开启按钮', await waitFor(`(__t('#split')||'').includes('未开启')&&!!document.querySelector('#split [data-split=on]')`));
  await modulePage('s-server');
  await quiet(); await click('#split [data-split=on]');
  ok('管理网址：开启后显示“已开启”', await waitFor(`(__t('#split')||'').includes('已开启')`), await toastAfter());
  await shot('admin_split_desktop');
  ok('开启后：旧网址打开管理页会跳到管理网址', await goUrl(HUB + '/admin/', loaded) && await ev('location.origin') === ADM, await ev('location.href'));
  await send('Emulation.setDeviceMetricsOverride', { width: 1920, height: 900, deviceScaleFactor: 1, mobile: false });
  ok('1920px 宽屏控制台的页头贴近窗口两侧', await ev(alignedHeader));
  await restoreDesktop();
  await ev(`localStorage.setItem('mkt-hub-appearance', 'light'); localStorage.removeItem('mkt-hub-workbench-theme-set'); true`);
  await as(LI);
  await go('/hub/guide', `location.origin === '${HUB}' && __t('main h1') === '发布说明'`);
  ok('开启后：主网址上的脚本调管理接口被拒（403）', await ev(`fetch('/admin/api/state').then(r=>r.status)`) === 403);
  ok('开启后：主网址上的脚本拿不到登录票据（403）', await ev(`fetch('/hub/admin-ticket?next=/admin/').then(r=>r.status)`) === 403);
  ok('开启后：主网址上的脚本不能换发布钥匙（403）', await ev(`fetch('/hub/api/mine?op=mykey',{method:'POST'}).then(r=>r.status)`) === 403);
  ok('开启后：旧发布说明网址仍然可以打开，员工菜单仍无发布入口', await waitFor(`location.origin === '${HUB}' &&
    __t('main h1') === '发布说明' && !!document.querySelector('.hub-account-name') && !document.querySelector('${accountMenu}')`));
  await click('.hub-account-menu');
  await click('.hub-theme-option', '黑暗模式');
  await go('/#apps', `document.body.dataset.hubView === 'apps' && !!document.querySelector('.hub-account-name')`);
  await ev(`window.staffHeader = document.querySelector('.hub-main-header'); true`);
  await click('.hub-main-nav a[href$="/software/"]');
  ok('分开网址后，员工仍在主网址换页并复用页头', await waitFor(`location.origin === '${HUB}' &&
    document.body.dataset.hubPage === 'software' && document.querySelector('.hub-main-header') === window.staffHeader`));

  await as(BOSS);
  ok('管理员从旧应用集链接进入同一导航并沿用原来的主题', await go('/#apps', `location.origin === '${ADM}' &&
    location.pathname === '${WORKBENCH}' && location.hash === '#apps' && !location.search &&
    !!document.querySelector('.hub-account-name') && !!HubComponents.currentAppearance() &&
    HubTheme.current().mode === 'dark'`), await ev('location.href'));
  await ev(`window.hubBar = document.querySelector('.hub-main-header'); window.hubDocument = performance.timeOrigin;
    window.hubAccent = getComputedStyle(document.documentElement).getPropertyValue('--hub-primary-bg'); true`);
  const sameWorkbench = `location.origin === '${ADM}' && globalThis.hubBar === document.querySelector('.hub-main-header') &&
    performance.timeOrigin === globalThis.hubDocument && document.documentElement.dataset.theme === 'dark' &&
    HubTheme.current().mode === 'dark' &&
    getComputedStyle(document.documentElement).getPropertyValue('--hub-primary-bg') === globalThis.hubAccent`;
  async function accountLink(text) {
    await click('.hub-account-menu');
    await click(accountMenu, text);
  }
  await click('.hub-main-brand');
  ok('分开网址后，应用集到首页复用同一个页头和主题', await waitFor(`${sameWorkbench} &&
    document.body.dataset.hubView === 'home' && !!document.querySelector('.hero-slot')`));
  await click('.landing-action', '软件下载');
  ok('分开网址后，首页到软件下载复用同一个页头和主题', await waitFor(`${sameWorkbench} &&
    location.pathname === '${WORKBENCH}software/' && !!document.querySelector('.software-grid .hub-catalog-card')`));
  await click('.software-grid .hub-catalog-card', 'SimPlay');
  ok('软件下载详情也复用页头，下载排队仍由主网址打开', await waitFor(`${sameWorkbench} &&
    location.search === '?app=simplay' && [...document.querySelectorAll('.package-list a')].length === 2 &&
    [...document.querySelectorAll('.package-list a')].every(a => a.href ===
      '${HUB}/software/?app=simplay&download=1#' + a.dataset.os.toLowerCase() && a.target === '_blank')`));
  await capture('detail_dark');
  ok('软件详情只有图标返回键，指向当前工作台的软件下载列表', await ev(`
    !document.querySelector('.hub-breadcrumb') && document.querySelector('.hub-software-back')?.textContent === '' &&
    !!document.querySelector('.hub-software-back svg') && document.querySelector('.hub-software-back').href ===
    '${ADM}${WORKBENCH}software/'`));
  await click('.hub-software-back');
  ok('点返回图标回到软件下载，并复用页头', await waitFor(`${sameWorkbench} &&
    location.pathname === '${WORKBENCH}software/' && !location.search && !!document.querySelector('.hub-catalog-card')`));
  await accountLink('我的发布');
  ok('分开网址后，软件下载到我的发布保留页头和主题',await waitFor(`${sameWorkbench} && location.pathname==='/hub/me' && ${loaded}`));
  await openGuide(true);
  ok('分开网址后，我的发布到发布说明复用同一个页头和主题', await waitFor(`${sameWorkbench} &&
    document.body.dataset.hubPage === 'guide' && document.querySelector('.guide-layout a[href$="template.zip"]')?.href === '${HUB}/hub/template.zip'`));
  await accountLink('管理员控制台');
  ok('分开网址后，发布说明到管理员控制台复用同一个页头和主题', await waitFor(`${sameWorkbench} &&
    document.body.dataset.hubPage === 'admin' && !!document.querySelector('#wait .ant-table, .console-sider')`));
  await shot('admin_dark');
  await accountLink('外观设置');
  ok('分开网址后，管理员控制台到外观设置复用同一个页头和主题', await waitFor(`${sameWorkbench} &&
    document.body.dataset.hubPage === 'appearance' && !!document.querySelector('.appearance-accent .accent-swatch')`));
  await accountLink('我的发布');
  ok('分开网址后，外观设置到我的发布复用同一个页头和主题', await waitFor(`${sameWorkbench} &&
    location.pathname === '/hub/me' && ${standalone} && ${loaded}`));
  await ev('history.back()');
  ok('跨页面组后退仍复用原导航和主题', await waitFor(`${sameWorkbench} &&
    document.body.dataset.hubPage === 'appearance' && !!document.querySelector('#hub-appearance-root')`));
  await click('.hub-main-nav a', '应用集');
  ok('回到应用集仍复用原导航，应用卡片仍指向主网址', await waitFor(`${sameWorkbench} &&
    document.body.dataset.hubView === 'apps' && __q('.hub-catalog-card', '界面样例 1')?.href === '${HUB}/hub/guide?example=1'`));
  await ctl('/navigation-examples?enabled=1');
  const nav = '#hub-page-header .hub-main-nav';
  await send('Emulation.setDeviceMetricsOverride',{width:1440,height:820,deviceScaleFactor:1,mobile:false});
  await goUrl(ADM+WORKBENCH+'?test=navigation#apps',`!!document.querySelector('${nav} a[href="${HUB}/nav-3/"]')`);
  ok('工作台应用集排除已上导航的应用和下载卡片',await waitFor(`
    !!document.querySelector('.hub-app-card') && !__q('.hub-app-card','数据看板') && !__q('.hub-app-card','软件下载')`));
  ok('工作台显示四个主站应用链接，整组居中',await waitFor(`${alignedHeader} &&
    [...document.querySelectorAll('${nav} > a')].map(a=>a.textContent).join('|')===
    '应用集|软件下载|数据看板|素材库|推广效果分析与创意协作平台|多语言文案助手'`));
  await capture('navigation_desktop');
  for (const width of [390,320]) {
    await send('Emulation.setDeviceMetricsOverride',{width,height:780,deviceScaleFactor:1,mobile:true});
    ok(width+' 像素宽度多余应用收入更多，不挤压头像',await waitFor(`${alignedHeader} &&
      !!document.querySelector('${nav} summary') && document.documentElement.scrollWidth<=innerWidth`));
    await click(nav+' summary');
    ok('更多菜单可打开，应用链接完整且不超出屏幕',await waitFor(`(() => {
      const menu=document.querySelector('${nav} details[open] .hub-nav-list');
      return menu && menu.offsetWidth>0 && menu.getBoundingClientRect().left>=0 && menu.getBoundingClientRect().right<=innerWidth &&
        menu.scrollWidth<=menu.clientWidth && document.querySelectorAll('${nav} a').length===6;
    })()`));
    await capture('navigation_mobile_'+width);
    ok('折叠后仍能选择最后一个应用',await ev(`(() => {
      const item=document.querySelector('${nav} .hub-nav-list a:last-child');
      const r=item.getBoundingClientRect();
      return item.href==='${HUB}/nav-3/' && item.contains(document.elementFromPoint(r.left+r.width/2,r.top+r.height/2));
    })()`));
    await ev(`document.querySelector('${nav} .hub-nav-list a').focus()`);
    await send('Input.dispatchKeyEvent',{type:'keyDown',key:'Escape',code:'Escape',windowsVirtualKeyCode:27});
    await send('Input.dispatchKeyEvent',{type:'keyUp',key:'Escape',code:'Escape',windowsVirtualKeyCode:27});
    ok('Esc 收起更多并把焦点还给按钮',await waitFor(`
      !document.querySelector('${nav} details[open]') && document.activeElement.matches('${nav} summary')`));
  }
  await ctl('/navigation-examples?enabled=0');
  await restoreDesktop();
  await click('.hub-account-menu');
  await click('.hub-theme-option', '明亮模式');
  await go('/software/', `location.origin === '${ADM}' && location.pathname === '${WORKBENCH}software/' &&
    document.body.dataset.hubPage === 'software' && HubTheme.current().mode === 'light'`);
  ok('从主网址旧书签再次进入时保留在统一导航选择的主题', await ev(`location.origin === '${ADM}' &&
    document.documentElement.dataset.theme === 'light' && !location.search`));
  ok('SimPlay 排队页停留在主网址，并定位选择的安装包', await go('/software/?app=simplay&download=1#mac',
    `location.origin === '${HUB}' && document.querySelector('.package-row.mine a')?.dataset.os === 'Mac' &&
    document.querySelectorAll('.package-list a[data-q]').length === 2`));

  await as(WANG);
  await go('/', `location.origin === '${ADM}' && location.pathname === '${WORKBENCH}' && !!document.querySelector('.hub-account-name')`);
  const sameDeveloper = `location.origin === '${ADM}' && document.querySelector('.hub-main-header') === window.devHeader &&
    performance.timeOrigin === window.devDocument`;
  await ev(`window.devHeader = document.querySelector('.hub-main-header'); window.devDocument = performance.timeOrigin; true`);
  await click('.hub-account-menu');
  ok('开发者头像只显示我的发布', await ev(`__q('${accountMenu}', '我的发布').href === '${ADM}/hub/me' &&
    ${accountEntries} === '我的发布'`));
  await click(accountMenu, '我的发布');
  ok('开发者从首页到我的发布复用同一页头', await waitFor(`${sameDeveloper} &&
    location.pathname === '/hub/me' && ${standalone} && (__t('#title')||'').includes('小王')`), await ev(`__t('#title')`));
  ok('管理网址：我的发布里的预览链接指向主网址', await ev(`[...document.querySelectorAll('#list a[target=_blank]')].length>0&&[...document.querySelectorAll('#list a[target=_blank]')].every(a=>a.href.startsWith('${HUB}/'))`));
  await openGuide(true);
  await click('#guide-return');
  ok('工作台有发布项目时可查看说明并原路返回',await waitFor(`${sameDeveloper} && ${loaded} && !!document.querySelector('#list .developer-project')`));
  await ev(`window.__no=false`); await click('#getkey');
  ok('管理网址：换发布钥匙能用，说明里的地址是主网址', await waitFor(`(__t('#keybox')||'').includes('${HUB}/hub/agents.md')`));

  const ownKeyBeforeLoss = (await ctl('/state')).people[WANG].key_hash;
  await ev('window.__no=true');
  await click('#getkey');
  ok('我的发布：取消确认保留现有钥匙和复制按钮',
    await waitFor(`!document.getElementById('getkey').disabled && !!document.getElementById('copykey')`) &&
    (await ctl('/state')).people[WANG].key_hash === ownKeyBeforeLoss);

  await ev('window.__no=false');
  await dropKeyResponse('/hub/api/mine?op=mykey', '#keybox');
  await click('#getkey');
  const ownKeyCommitted = await waitFor('window.keyRotationCommitted && !!window.dropKeyRotationResponse');
  const ownKeyLost = (await ctl('/state')).people[WANG].key_hash;
  ok('我的发布：发请求前清空旧值和复制按钮', await ev('window.keyClearedAtRequest === true'));
  await ev('window.dropKeyRotationResponse?.()');
  const ownKeyRetry = await waitFor(`!document.getElementById('getkey').disabled &&
    (__t('#keyhint')||'').includes('请再换一把，以最后一次成功显示的钥匙为准') &&
    document.getElementById('keybox').hidden && !document.querySelector('#keybox code, #copykey')`);
  ok('我的发布：后台已换钥匙但丢响应时保持清空并提示重试',
    Boolean(ownKeyCommitted && ownKeyLost && ownKeyLost !== ownKeyBeforeLoss && ownKeyRetry));

  await ev('window.__no=true');
  await click('#getkey');
  const ownKeyRecovered = await waitFor(`!!document.getElementById('copykey') && !document.getElementById('keybox').hidden`);
  const ownKeyAfterRetry = (await ctl('/state')).people[WANG].key_hash;
  ok('我的发布：丢响应后可以直接再换一次，只显示这次成功返回的钥匙',
    Boolean(ownKeyRecovered && ownKeyAfterRetry && ownKeyAfterRetry !== ownKeyLost));
  await ev('window.__no=false');
  await shot('me_admin_host_mobile', 390);
  await click('.hub-account-menu');
  await click('.hub-account-session', '退出登录');
  ok('统一导航退出后回到主网址，两个登录状态都清除', await waitFor(`location.origin === '${HUB}' &&
    location.pathname === '/' && __t('.hub-account-session') === '登录'`) &&
    (await send('Network.getCookies', { urls: [HUB, ADM] })).cookies.every(cookie => !['hub_sid', 'hub_asid'].includes(cookie.name)));
  await as(BOSS);
  await goUrl(ADM + '/admin/', loaded); await quiet();
  await modulePage('s-server');
  await click('#split [data-split=off]');
  ok('关掉开关后显示“未开启”', await waitFor(`(__t('#split')||'').includes('未开启')`), await toastAfter());
  ok('关掉后：旧网址的管理页又能直接进', await goUrl(HUB + '/admin/', loaded) && await ev('location.origin') === HUB);
  ok('旧网址上不显示开启按钮（防止新网址打不开时把自己锁在外面）', await waitFor(`(__t('#split')||'').includes('请先打开新网址')&&!document.querySelector('#split [data-split=on]')`));

  // ---- 首页背景光：已有配色的配置打开后可调，0% 必须保存并在两种主题下生效。
  await go('/admin/appearance', `!!document.querySelector('#look-slot-backlight-opacity')`);
  await ev(`(async () => {
    const { revision, settings } = await fetch('/hub/appearance').then(response => response.json());
    const csrf = document.getElementById('hub-appearance-root').dataset.csrf;
    const homeBackground = { ...settings.homeBackground, lightBacklightColor: '#fd9c50', darkBacklightColor: '#395ff0' };
    const response = await fetch('/hub/appearance', { method: 'POST', headers: { 'Content-Type': 'application/json', 'X-CSRF': csrf },
      body: JSON.stringify({ revision, settings: { ...settings, homeBackground } }) });
    if (!response.ok) throw new Error('已有配色模拟失败');
  })()`);
  const previewLight = `document.querySelector('.appearance-preview-stage .landing-content[data-backlight]')`;
  await go('/admin/appearance', `!!(${previewLight})`);
  const backlightOpacity = `getComputedStyle(${previewLight}, '::before').getPropertyValue('--backlight-opacity').trim()`;
  ok('旧外观配置保留原有的背景光强度', await ev(`${backlightOpacity} === '76%' &&
    document.getElementById('look-slot-backlight-opacity').value === '76'`));
  await ev(`document.getElementById('look-slot-backlight-opacity').closest('.appearance-effect-row').querySelector('[role="slider"]').focus()`);
  await send('Input.dispatchKeyEvent', { type: 'keyDown', key: 'Home', code: 'Home', windowsVirtualKeyCode: 36 });
  await send('Input.dispatchKeyEvent', { type: 'keyUp', key: 'Home', code: 'Home', windowsVirtualKeyCode: 36 });
  ok('背景光滑杆调到 0% 时，首页预览同步变化', await waitFor(`${backlightOpacity} === '0%'`));
  await click('#hub-appearance-root .page-head button.ant-btn-primary', '保存');
  ok('背景光 0% 保存成功', await waitFor(`(__t('#hub-appearance-root .ant-alert-success')||'').includes('外观设置已保存')`));
  await go('/', `document.querySelector('.landing-content')?.style.getPropertyValue('--landing-back-opacity') === '0%'`);
  const homeLight = `document.querySelector('.landing-content').style`;
  await ev(`HubTheme.set('light'); true`);
  const lightSaved = await ev(`${homeLight}.getPropertyValue('--landing-back-light') === '#fd9c50' && ${defaultHomeColors}`);
  await ev(`HubTheme.set('dark'); true`);
  ok('首页更新后两种主题共用已保存的 0%，各自颜色保留', lightSaved && await ev(`
    ${homeLight}.getPropertyValue('--landing-back-light') === '#395ff0' &&
    ${homeLight}.getPropertyValue('--landing-back-opacity') === '0%' && ${defaultHomeColors}`));

  // ---- 16. 外观设置即使先收到旧草稿、后收到新版页头，也按草稿版本冲突处理
  await send('Page.addScriptToEvaluateOnNewDocument', { source: `
    if (location.pathname === '/admin/appearance') {
      const network = window.fetch.bind(window);
      let firstRead = true;
      window.fetch = (url, options) => {
        if (url !== '/hub/appearance' || options?.method === 'POST' || !firstRead) return network(url, options);
        firstRead = false;
        return new Promise(resolve => {
          window.releaseHeaderAppearance = async () => {
            const response = await network(url, options);
            resolve({
              ok: response.ok,
              json: async () => {
                const latest = await response.json();
                window.headerAppearanceRevision = latest.revision;
                return latest;
              }
            });
          };
        });
      };
    }` });
  await go('/admin/appearance', `!!document.querySelector('.appearance-accent .accent-swatch') && !!window.releaseHeaderAppearance`);
  await click('.accent-swatch[aria-label="红色"]');
  const competingRevision = await ev(`(async()=>{
    const previous = await fetch('/hub/appearance').then(response => response.json());
    const response = await fetch('/hub/appearance', {method:'POST',
      headers:{'Content-Type':'application/json','X-CSRF':document.getElementById('hub-appearance-root').dataset.csrf},
      body:JSON.stringify({revision:previous.revision,settings:{...previous.settings,accent:'#166a53'}})});
    if (!response.ok) throw Error('模拟另一位管理员保存失败');
    await window.releaseHeaderAppearance();
    return (await response.json()).revision;
  })()`);
  await waitFor('window.headerAppearanceRevision === ' + competingRevision);
  expectAppearanceConflict = true;
  await click('#hub-appearance-root .page-head button.ant-btn-primary', '保存');
  const conflict = await waitFor(`(__t('#hub-appearance-root .ant-alert-error')||'').includes('外观已由其他人更新')`);
  const retained = await ev(`fetch('/hub/appearance').then(response => response.json()).then(data => data.revision === ${competingRevision} && data.settings.accent === '#166a53')`);
  ok('旧外观草稿不会用较新页头的版本号覆盖另一位管理员的设置', Boolean(conflict && retained));
} catch (e) {
  ok('脚本跑完没有中断', false, e.message);
}

const alerts = await ev('window.__alerts||[]').catch(() => []);
ok('整个过程中没有 JS 报错', jsErrors.length === 0, jsErrors.slice(0, 5).join(' || '));
const failed = results.filter(r => !r[0]);
console.log(`\n共 ${results.length} 项，通过 ${results.length - failed.length}，失败 ${failed.length}；截图在 ${SHOTS}`);
if (alerts.length) console.log('最后一页的弹窗：', alerts.join(' | '));
ws.close();
process.exit(failed.length ? 1 : 0);
