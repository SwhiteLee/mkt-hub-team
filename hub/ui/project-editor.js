// 管理员和作者共用。只发送改过的版本字段，上传前在本机预览、裁剪和缩小。
(() => {
  'use strict';
  const esc = value => String(value ?? '').replace(/[&<>"']/g, c =>
    ({'&':'&amp;', '<':'&lt;', '>':'&gt;', '"':'&quot;', "'":'&#39;'}[c]));
  const btn = (text,key,attrs='') => '<button type="button" data-do="'+key+'" '+attrs+'>'+text+'</button>';
  const image = (src,name) => src ? '<img alt="" src="'+esc(src)+'">' : esc(Array.from(name||'项')[0]);
  function drawer(title, source, signal, host) {
    const dialog = document.createElement('dialog');
    dialog.className = 'project-window';
    dialog.setAttribute('aria-label',title);
    dialog.innerHTML = '<form class="project-form"><header><h2>'+title+'</h2>'+
      btn('×','cancel','aria-label="关闭" class="project-x"')+'</header><div class="project-scroll"></div>'+
      '<div class="project-error" role="alert"></div><footer></footer></form>';
    (host || document.body).append(dialog);
    const $ = selector => dialog.querySelector(selector);
    const form = $('form');
    const error = e => { $('.project-error').textContent = e?.message || e || ''; };
    function close() {
      // 原生 close 事件延后派发。同步移除旧表单，避免下一次取消命中旧按钮或被旧弹窗抢回焦点。
      if (!dialog.isConnected) return;
      dialog.removeEventListener('close',close);
      signal.removeEventListener('abort',close);
      if (dialog.open) dialog.close();
      dialog.remove();
      if (!signal.aborted && source.isConnected) source.focus({preventScroll:true});
    }
    dialog.addEventListener('close',close,{once:true});
    signal.addEventListener('abort',close,{once:true});
    dialog.addEventListener('click',e=>{
      if(e.target.closest('[data-do=cancel]') && !form.inert)close();
    });
    dialog.addEventListener('cancel',e=>{
      e.preventDefault();
      if (!form.inert) close();
    });
    const submit = run => form.addEventListener('submit',async e=>{
      e.preventDefault();
      if(form.inert)return;
      error('');
      form.inert = true;
      try {await run();close();}
      catch(e){error(e);}
      finally {form.inert = false;}
    });
    return {dialog,$,form,submit,error,close};
  }
  async function read(file) {
    if(!['image/png','image/jpeg','image/webp'].includes(file.type))throw Error('支持 PNG、JPG 和 WebP 图片。');
    if(file.size > 16*1024*1024)throw Error('原图过大，请选择 16 MB 以内的图片。');
    const img = new Image(), url=URL.createObjectURL(file);
    try { img.src=url; await img.decode(); return img; }
    catch{throw Error('图片读取失败，请换一张。');}
    finally {URL.revokeObjectURL(url);}
  }
  function asShot(img,format){
    // 兼容只提供 PNG 的环境，限制单张像素数以便一次保存两个版本。
    const png=format==='png';
    const ratio=Math.min(1,2000/Math.max(img.width,img.height),png?Math.sqrt(520000/(img.width*img.height)):1);
    const canvas=document.createElement('canvas');
    canvas.width=Math.max(1,Math.round(img.width*ratio));
    canvas.height=Math.max(1,Math.round(img.height*ratio));
    canvas.getContext('2d').drawImage(img,0,0,canvas.width,canvas.height);
    return {url:canvas.toDataURL(png?'image/png':'image/webp',.9),illustration:false};
  }
  function edit({app,peers,admin=false,source,signal,save}) {
    const {dialog,$,form,submit,error} = drawer('编辑信息',source,signal,source.closest('.operations'));
    const rows=peers.filter(p=>p.id===app.id||p.stage!=='lab'||p.status!=='approved').map(p=>({
      ...p, desc:p.desc||'', how:p.how||'', shots:[...(p.screenshots||[])], auto:p.auto_screens!==false, selected:0
    }));
    let current=rows.find(p=>p.id===app.id),icon=app.icon,iconChanged=false,crop=null,drag=null;
    const canPin=admin&&app.type!=='download'&&app.status==='listed'&&!app.personal;
    const stage=p=>p.stage==='live'?'正式版':p.personal?'个人版':'内测版';
    dialog.classList.add('project-edit');
    form.classList.add('metadata-edit');
    form.noValidate=true;
    $('.project-scroll').innerHTML =
      '<section><div class="project-split"><strong>'+(app.fixed?'固定入口':'基本信息')+'</strong><small>'+
      (app.fixed?'网址和访问权限保持不变':'内测版与正式版共用')+'</small></div>'+
      '<div class="project-avatar"><span class="project-icon"></span><div><div class="project-tools">'+
      btn('更换图标','icon')+btn('删除','remove-icon','class="pj-danger"')+'</div>'+
      '<small>建议 512 × 512，支持 PNG、JPG、WebP</small></div></div>'+
      '<div class="project-crop" hidden><canvas width="512" height="512" aria-label="裁剪预览"></canvas><div>'+
      ['缩放','水平','垂直'].map((s,i)=>'<label>'+s+'<input type="range" min="'+(i?0:100)+'" max="'+(i?100:400)+'" value="'+(i?50:100)+'"></label>').join('')+
      '<div class="project-tools">'+btn('取消','cancel-crop')+btn('完成裁剪','crop')+'</div></div></div>'+
      '<div class="project-two"><label>项目名称<input name="name" required maxlength="40" value="'+esc(app.name)+'"></label>'+
      '<label>分类<input name="group" required maxlength="20" value="'+esc(app.group==='同事的工具'?'团队工具':app.group||'团队工具')+'"></label></div>'+
      (canPin?'<label class="project-pin"><span>上导航<small>移到「软件下载」右侧，同时从应用集移除。</small></span>'+
        '<input type="checkbox" name="in_nav" aria-label="上导航" role="switch" '+(app.in_nav?'checked':'')+'></label>':'')+
      '</section><section class="project-version"></section><input type="file" hidden accept="image/png,image/jpeg,image/webp">';
    $('footer').innerHTML='<small>保存后立即生效</small>'+btn('取消','cancel','data-editor-cancel')+'<button type="submit" class="pj-primary">保存修改</button>';
    const file=$('input[type=file]'), cropping=$('.project-crop');
    const proof=document.createElement('aside');proof.className='project-proof';
    dialog.prepend(proof);
    function preview(){
      const name=form.elements.name.value;
      form.querySelector('.project-icon').innerHTML=image(icon,name);
      $('[data-do=remove-icon]').hidden=!icon;
      $('[data-do=icon]').textContent=icon?'更换图标':'上传图标';
      const pic=current.shots[current.selected];
      proof.innerHTML='<div class="project-split"><strong>实时预览</strong><small>'+esc(form.elements.group.value)+
        (app.fixed?'':' · '+stage(current))+'</small></div><div class="project-avatar"><span class="project-icon">'+image(icon,name)+'</span>'+
        '<div><h2>'+esc(name)+'</h2><small>'+esc(current.version)+'</small></div></div><p>'+esc(current.desc)+'</p>'+
        (pic?'<figure><img src="'+esc(pic.url)+'" alt="截图预览">'+(pic.illustration?'<span>功能示意图</span>':'')+'</figure>':'')+
        (current.how?'<strong>安装说明</strong><p>'+esc(current.how)+'</p>':'');
    }
    function paint(){
      const s=current.shots,n=s.length;
      const i=current.selected=Math.max(0,Math.min(current.selected,n-1));
      preview();
      const block=$('.project-shots');
      if(!block)return;
      block.innerHTML='<div class="project-split"><strong>软件截图 <small>选填 · '+n+' / 5</small></strong>'+
        (n>1?'<small>可拖动排序，首张为封面</small>':'')+'</div>'+
        '<div class="project-film">'+s.map((pic,j)=>btn('<img draggable="false" src="'+esc(pic.url)+'" alt="">'+
          '<span>'+(j+1)+'</span>','pick','data-index="'+j+'" draggable="true" aria-label="选择第 '+(j+1)+' 张" aria-pressed="'+(j===i)+'"')).join('')+
        (n<5?btn('＋','add','aria-label="上传截图"'):'')+'</div>'+
        '<div class="project-tools">'+(n?btn('放大','zoom')+btn('左移','left',i?'':'disabled')+btn('右移','right',i<n-1?'':'disabled')+
          btn('替换','replace')+btn('删除','remove','class="pj-danger"')+(s[i].illustration?'<small>功能示意图</small>':''):
          current.auto?'<small>发布时可自动补图</small>':'<small>已关闭自动补图</small>'+btn('恢复自动补图','auto'))+'</div>';
    }
    function switchVersion(p){
      current=p;
      $('.project-version').innerHTML='<div class="project-split"><strong>'+(app.fixed?'展示信息':'版本信息')+'</strong>'+
        (rows.length<2?'':'<div class="project-segment">'+rows.map((row,i)=>btn(stage(row)+(row.version?' '+esc(row.version):''),'version',
          'data-i="'+i+'" aria-pressed="'+(row===p)+'"')).join('')+'</div>')+'</div>'+
        '<label>功能简介<textarea name="desc" maxlength="240" rows="3" required placeholder="简要说明能做什么">'+esc(p.desc)+'</textarea></label>'+
        (p.type==='download'?'<div class="project-shots"></div><label>安装说明<textarea name="how" maxlength="600" rows="3">'+esc(p.how)+'</textarea></label>':'');
      paint();
    }
    function cropIcon(){
      const [z,x,y]=[...cropping.querySelectorAll('input')].map(r=>+r.value/100);
      const size=Math.min(crop.width,crop.height)/z, ctx=$('canvas').getContext('2d');
      ctx.clearRect(0,0,512,512);
      ctx.drawImage(crop,(crop.width-size)*x,(crop.height-size)*y,size,size,0,0,512,512);
    }
    function finishCrop(){
      icon=$('canvas').toDataURL('image/png');iconChanged=true;crop=null;cropping.hidden=true;preview();
    }
    file.addEventListener('change',async()=>{
      const files=[...file.files];
      if(!files.length)return;
      const action=file.dataset.action;
      form.inert=true;
      try {
        if(action==='add'&&current.shots.length+files.length>5)throw Error('每个版本最多 5 张截图。');
        if(action==='icon'){
          crop=await read(files[0]);
          cropping.querySelectorAll('input').forEach(input=>input.value=input.defaultValue);
          cropping.hidden=false;cropIcon();
        }else{
          const pics=[];
          for(const f of files)pics.push(asShot(await read(f),app.upload_format));
          if(action==='replace')current.shots[current.selected]=pics[0];
          else{current.shots.push(...pics);current.selected=current.shots.length-1;}
          current.dirty=true;paint();
        }
      }catch(e){error(e);}finally{form.inert=false;}
    });
    function reorder(from,to){
      if(from==null||to<0||to>=current.shots.length)return;
      current.shots.splice(to,0,current.shots.splice(from,1)[0]);
      current.selected=to;current.dirty=true;paint();
    }
    form.addEventListener('dragstart',e=>{
      const b=e.target.closest('[draggable=true]');
      if(b){drag=Number(b.dataset.index);e.dataTransfer.setData('text/plain',String(drag));}
    });
    form.addEventListener('dragover',e=>{if(drag!=null)e.preventDefault();});
    form.addEventListener('drop',e=>{
      e.preventDefault();
      const b=e.target.closest('[data-index]');
      if(b)reorder(drag,Number(b.dataset.index));
      drag=null;
    });
    form.addEventListener('dragend',()=>drag=null);
    form.addEventListener('input',e=>{
      if(e.target.type==='range'){cropIcon();return;}
      if(['how','desc'].includes(e.target.name))current[e.target.name]=e.target.value;
      preview();
    });
    form.addEventListener('click',e=>{
      const b=e.target.closest('[data-do]');
      if(!b)return;
      error('');
      const i=current.selected,key=b.dataset.do;
      switch(key){
        case 'icon':case 'replace':case 'add':
          file.dataset.action=key;file.multiple=key==='add';file.value='';file.click();break;
        case 'crop':finishCrop();break;
        case 'remove-icon':icon=null;iconChanged=true;preview();
        case 'cancel-crop':crop=null;cropping.hidden=true;break;
        case 'version':switchVersion(rows[+b.dataset.i]);break;
        case 'pick':current.selected=+b.dataset.index;paint();$('.project-film [aria-pressed=true]').focus({preventScroll:true});break;
        case 'left':case 'right':reorder(i,i+(key==='left'?-1:1));break;
        case 'remove':current.shots.splice(i,1);current.dirty=true;if(!current.shots.length)current.auto=false;paint();break;
        case 'auto':current.auto=true;current.dirty=true;paint();break;
        case 'zoom':{
          const d=document.createElement('dialog');
          d.className='project-enlarge';
          d.innerHTML=btn('×','close','aria-label="关闭大图"')+'<img alt="截图预览" src="'+esc(current.shots[i].url)+'">';
          dialog.append(d);d.addEventListener('click',()=>d.close());
          d.addEventListener('close',()=>d.remove(),{once:true});d.showModal();break;
        }
      }
    });
    submit(async()=>{
      if(crop)finishCrop();
      const {name,group,in_nav}=form.elements;
      const data={id:app.id,revision:app.revision,name:name.value.trim(),group:group.value.trim(),versions:[]};
      if(!data.name||!data.group)throw Error('请填写项目名称和分类。');
      if(in_nav)data.in_nav=in_nav.checked;
      if(iconChanged)data.icon=icon;
      for(const p of rows){
        const old=peers.find(a=>a.id===p.id);
        const row={id:p.id,revision:p.revision};
        if(!p.desc.trim()){switchVersion(p);throw Error('请填写功能简介。');}
        if(p.desc!==old.desc)row.desc=p.desc;
        if(p.type==='download'&&p.how!==old.how)row.how=p.how;
        if(p.dirty){row.screenshots=p.shots.map(x=>x.url);row.auto_screens=p.auto;}
        data.versions.push(row);
      }
      await save(data);
    });
    switchVersion(current);dialog.showModal();form.elements.name.focus({preventScroll:true});
  }
  const labels={waiting_backend:'待补后台',pending:'审批中',rejected:'已拒绝',approved:'已批准',active:'已开通',applying:'正在生效',
    failed:'生效失败',revoking:'撤回中',missing:'已移除',disabled:'已停用',paused:'已暂停',on:'已开通',off:'未申请'};
  function access({app,peers,resources,signal,source,save}){
    const {dialog,$,form,submit,error}=drawer('申请权限',source,signal);
    const tabs=[];
    const supported=peers.find(p=>['python','node'].includes(p.type));
    for(const kind of ['shares','directory']){
      const records=(supported||app)[kind]||[];
      const items=(resources[kind]||[]).map(x=>{
        const old=records.find(r=>r.id===x.id);
        return {...x,state:x.enabled===false?'disabled':old?.state||'off',text:old?.text||''};
      });
      tabs.push({kind,name:kind==='shares'?'Share 素材库':'通讯录',items});
    }
    tabs.push({kind:'notice',name:'钉钉通知',items:Object.entries(app.notice||{}).map(([id,state])=>({
      id,state,name:id==='personal'?'个人通知':'群消息',text:id==='personal'?'向指定同事发送工作通知':'向已配置的钉钉群发送消息'
    }))});
    const chosen=new Set();
    const allowed=x=>x.state==='off'||x.state==='rejected';
    const count=()=>{ $('output').textContent='已选 '+chosen.size+' 项';$('[type=submit]').disabled=!chosen.size; };
    let tab=tabs[0];
    $('.project-scroll').innerHTML='<div class="project-avatar"><span class="project-icon">'+image(app.icon,app.name)+
      '</span><div><strong>'+esc(app.name)+'</strong><small>内测版和正式版共用已申请的权限</small></div></div>'+
      '<div class="project-segment" role="group" aria-label="权限类别">'+tabs.map(t=>btn(t.name,t.kind)).join('')+'</div>'+
      '<p class="pj-prerequisite" hidden>可以先申请。请再发布带 Python 或 Node 后台的版本，管理员才能审批。纯网页和中转版本不能读取这些资料。</p>'+
      '<input type="search" placeholder="按名称或编号查找" aria-label="搜索权限">'+
      '<div class="project-split"><small class="pj-count"></small>'+btn('全选未申请项','select')+'</div>'+
      '<div class="pj-options"></div><label>申请理由（选填）<textarea maxlength="300" rows="2" placeholder="说明使用场景"></textarea></label>';
    $('footer').innerHTML='<output></output>'+btn('取消','cancel')+'<button type="submit" class="pj-primary">提交申请</button>';
    const search=$('input[type=search]');
    const visible=()=>tab.items.filter(x=>(x.name+' '+x.id).toLowerCase().includes(search.value.toLowerCase().trim()));
    function render(){
      form.querySelectorAll('.project-segment button').forEach(b=>b.setAttribute('aria-pressed',String(b.dataset.do===tab.kind)));
      search.hidden=tab.kind==='notice';
      $('.pj-prerequisite').hidden=!!supported||tab.kind==='notice';
      const shown=visible(), all=shown.filter(x=>x.state==='off');
      $('.pj-count').textContent='共 '+shown.length+' 项'+(tab.kind==='shares'?' · 申请数量不限':'');
      const toggle=$('[data-do=select]');
      toggle.disabled=!all.length;
      toggle.textContent=all.length&&all.every(x=>chosen.has(x))?'取消全选':'全选未申请项';
      $('.pj-options').innerHTML=shown.map((x,i)=>'<label><input type="checkbox" data-i="'+i+'" '+
        (allowed(x)?'':'disabled ')+(chosen.has(x)?'checked':'')+'><span>'+esc(x.name)+
        (tab.kind!=='notice'?'<small>'+esc(x.id)+'</small>':'')+
        (x.text&&x.text!==labels[x.state]?'<small>'+esc(x.text)+'</small>':'')+'</span><small>'+esc(labels[x.state]||x.state)+'</small></label>').join('')||
        '<small class="pj-empty">'+(search.value?'没有匹配的项目，请换个关键词。':tab.kind==='shares'?'还没有素材库，请联系管理员登记。':'还没有通讯录名单，请联系管理员新增。')+'</small>';
      count();
    }
    form.addEventListener('change',e=>{
      if(e.target.type!=='checkbox')return;
      const item=visible()[+e.target.dataset.i];
      if(item&&allowed(item)){if(e.target.checked)chosen.add(item);else chosen.delete(item);}
      render();$('.pj-options input[data-i="'+e.target.dataset.i+'"]')?.focus({preventScroll:true});
    });
    form.addEventListener('click',e=>{
      const key=e.target.closest('[data-do]')?.dataset.do;
      const pick=tabs.find(t=>t.kind===key);
      if(pick){tab=pick;search.value='';render();$('.pj-options').scrollTop=0;}
      if(key==='select'){
        const all=visible().filter(x=>x.state==='off'), clear=all.every(x=>chosen.has(x));
        all.forEach(x=>clear?chosen.delete(x):chosen.add(x));render();
      }
    });
    search.addEventListener('input',render);
    submit(async()=>{
      if(!chosen.size)throw Error('请先选择需要的权限。');
      const body={id:app.id,reason:$('textarea').value,access_revisions:app.access_revisions};
      for(const t of tabs)body[t.kind]=t.items.filter(x=>chosen.has(x)).map(x=>x.id);
      await save(body);
    });
    render();dialog.showModal();
  }
  window.HubProjects={edit,access,labels};
})();
