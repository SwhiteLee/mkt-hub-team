HubNavigation.register('software', ({ main, signal }) => {
  const gallery=main.querySelector('.shot-gallery');
  if(gallery){
    const frames=[...gallery.querySelectorAll('[data-frame]')];
    const picture=gallery.querySelector('.shot-main img');
    const label=gallery.querySelector('.shot-label');
    const modal=document.createElement('dialog');
    modal.className='shot-modal';
    modal.setAttribute('aria-label','软件截图');
    modal.innerHTML='<header><span></span><button type="button" data-zoom>放大 2×</button><button type="button" data-close aria-label="关闭大图">×</button></header><div class="shot-stage"><div class="shot-pan"><img alt="软件截图"></div></div>';
    const stage=modal.querySelector('.shot-stage');
    gallery.querySelectorAll('[data-slide]').forEach(b=>stage.append(b.cloneNode(true)));
    gallery.append(modal);
    let index=0;
    function zoom(on){
      modal.classList.toggle('zoomed',on);
      modal.querySelector('[data-zoom]').textContent=on?'还原':'放大 2×';
      const pan=modal.querySelector('.shot-pan');
      pan.scrollLeft=(pan.scrollWidth-pan.clientWidth)/2;
      pan.scrollTop=(pan.scrollHeight-pan.clientHeight)/2;
    }
    function show(n){
      if(frames.length){
        index=(n+frames.length)%frames.length;
        frames.forEach((f,i)=>f.setAttribute('aria-pressed',String(i===index)));
        picture.src=frames[index].querySelector('img').src;
        label.hidden=frames[index].dataset.demo!=='1';
        gallery.querySelector('output').textContent=(index+1)+' / '+frames.length;
      }
      modal.querySelector('img').src=picture.src;
      modal.querySelector('header span').textContent=(label.hidden?'软件截图':'功能示意图')+(frames.length?'　'+(index+1)+' / '+frames.length:'');
      zoom(false);
    }
    gallery.addEventListener('click',e=>{
      const b=e.target.closest('button');
      if(e.target===modal||b?.hasAttribute('data-close'))return modal.close();
      if(b?.classList.contains('shot-main')){show(index);modal.showModal();return;}
      if(b?.hasAttribute('data-zoom')||e.target.closest('.shot-pan'))zoom(!modal.classList.contains('zoomed'));
      if(b?.dataset.slide)show(index+Number(b.dataset.slide));
      if(b?.dataset.frame)show(Number(b.dataset.frame));
    },{signal});
    document.addEventListener('keydown',e=>{
      if(e.defaultPrevented||e.target.closest('input,select,textarea,[contenteditable=true]')||
        (!modal.open&&document.querySelector('dialog[open]')))return;
      if(frames.length&&['ArrowLeft','ArrowRight'].includes(e.key)){
        e.preventDefault();show(index+(e.key==='ArrowLeft'?-1:1));
      }
    },{signal});
    let touch;
    gallery.addEventListener('touchstart',e=>{touch=e.touches[0]},{signal,passive:true});
    gallery.addEventListener('touchend',e=>{
      if(!touch||modal.classList.contains('zoomed')&&modal.open)return;
      const dx=e.changedTouches[0].clientX-touch.clientX,dy=e.changedTouches[0].clientY-touch.clientY;
      if(Math.abs(dx)>40&&Math.abs(dx)>Math.abs(dy))show(index+(dx<0?1:-1));
      touch=null;
    },{signal,passive:true});
    signal.addEventListener('abort',()=>modal.close(),{once:true});
  }
  const key = location.hash.slice(1);
  const legacyTile = key ? document.getElementById(key) : null;
  if (legacyTile?.matches('.software-tile')) {
    location.replace(legacyTile.href);
    return;
  }

  const agent = navigator.userAgent;
  const desktopMac = /Macintosh|Mac OS X/.test(agent) && !/iPhone|iPad/.test(agent);
  const os = desktopMac ? 'Mac' : /Windows/.test(agent) ? 'Windows' : '';
  const queuePage = new URLSearchParams(location.search).get('download') === '1';
  const chosen = queuePage ? ['Windows', 'Mac'].find(platform => platform.toLowerCase() === key) : '';
  const platform = chosen || os;
  if (platform) for (const list of main.querySelectorAll('.package-list.many')) {
    const selected = list.querySelector('[data-os="' + platform + '"]');
    if (!selected) continue;
    const row = selected.closest('.package-row');
    row.classList.add('mine');
    const hint = row.querySelector('small');
    const badge = chosen ? '已选' : '推荐';
    hint.append(hint.textContent ? ' · ' + badge : badge);
  }

  function status(link, message, state) {
    const label = link.closest('.package-list').querySelector('.status');
    label.textContent = message;
    label.className = state ? 'status ' + state : 'status';
  }

  function reset(link) {
    link.classList.remove('waiting');
    link.querySelector('span').textContent = link.dataset.label;
  }

  async function fetchQueue(url, options) {
    const response = await fetch(url, { cache: 'no-store', signal, ...options });
    if (!response.ok) throw new Error('Download queue unavailable');
    return response.json();
  }

  async function join(link) {
    const base = link.dataset.base;
    link.dataset.label = link.querySelector('span').textContent;
    link.classList.add('waiting');
    link.querySelector('span').textContent = '排队中…';
    status(link, '正在取号…', 'wait');
    try {
      let state = await fetchQueue(base + 'queue/join', {
        method: 'POST', headers: { 'Content-Type': 'application/json' }, body: JSON.stringify({ target: link.dataset.q }),
      });
      while (!signal.aborted && !state.ready) {
        const ahead = state.ahead > 0 ? '排队中，前面还有 ' + state.ahead + ' 人' : '排队中，马上轮到你';
        status(link, ahead + '（同时下载最多 ' + state.capacity + ' 人，请不要关闭本页）', 'wait');
        await new Promise(resolve => setTimeout(resolve, 1000));
        if (signal.aborted) return;
        state = await fetchQueue(base + 'queue/' + state.ticket);
      }
      if (signal.aborted || !state.url) return;
      reset(link);
      status(link, '已开始下载，请留意浏览器的下载列表', 'ok');
      location.href = base + state.url.replace(/^\/downloads\//, '');
    } catch {
      if (signal.aborted) return;
      reset(link);
      status(link, '暂时无法下载，请稍后再试', 'bad');
    }
  }

  main.addEventListener('click', event => {
    const link = event.target.closest?.('a[data-q]');
    if (!link) return;
    event.preventDefault();
    if (!link.classList.contains('waiting')) join(link);
  }, { signal });
});
