HubNavigation.register('me', ({ query, signal }) => {
const listen = (event, action) => document.addEventListener(event, action, { signal });
const { Button, Card, Select } = antd;
const h = React.createElement;
const { mount, renderMarkup, upgrade, dialog: antDialog } = HubComponents;
const dialogs = [query('#personal-dialog'), query('#group-dialog')];
for (const dialog of dialogs) dialog.querySelectorAll('button').forEach(upgrade);
upgrade(query('#getkey'));
dialogs.forEach(antDialog);
const MAIN=document.getElementById('hub-page-header')?.dataset.mainOrigin || location.origin;
HubAccount.current().then(user=>{
  if(!signal.aborted)query('#publish-guide').href=HubAccount.routes(user,MAIN).guide;
});
const $=query, esc=s=>String(s??'').replace(/[&<>"']/g,c=>({'&':'&amp;','<':'&lt;','>':'&gt;','"':'&quot;',"'":'&#39;'}[c]));
const publication=a=>{const stamp=v=>!Number.isFinite(new Date(v*1000).getTime())?'时间未记录':new Intl.DateTimeFormat('zh-CN',{timeZone:'Asia/Shanghai',year:'numeric',month:'2-digit',day:'2-digit',hour:'2-digit',minute:'2-digit',hour12:false}).format(new Date(v*1000))+' 北京时间';return a.updated_at?'更新 '+stamp(a.updated_at):a.first_published_at?'发布 '+stamp(a.first_published_at):a.published_at?'最近发布/更新 '+stamp(a.published_at):'发布时间未记录';};
const when=s=>{if(!s)return'';const d=new Date(s*1000);return(d.getMonth()+1)+'月'+d.getDate()+'日 '+d.toTimeString().slice(0,5)};
function publications(apps){
  const groups=new Map();
  for(const a of apps){
    if(a.stage==='lab'&&a.status==='approved')continue;
    const key=a.owner_slug&&a.slug?JSON.stringify([a.owner_slug,a.slug]):a.id;
    if(!groups.has(key))groups.set(key,{});
    groups.get(key)[a.stage==='live'?'live':'draft']=a;
  }
  return [...groups.values()].sort((a,b)=>Math.max(b.live?.published_at||0,b.draft?.published_at||0)-Math.max(a.live?.published_at||0,a.draft?.published_at||0));
}
function setupGroupNotices(me){
  const dialog=$('#group-dialog'), select=$('#group-choice'), status=$('#group-status');
  let groupId='', choices=[];
  function drawSelect(){
    const enabled=active?.enabled&&!active.busy&&choices.length>0;
    mount(select,h(Select,{value:groupId||undefined,placeholder:'请选择群',disabled:!enabled,
      options:choices,'aria-label':'我给这个应用添加的群',showSearch:{optionFilterProp:'label'},
      getPopupContainer:trigger=>trigger.parentElement,
      onChange:value=>{groupId=value;selectionChanged();}}),true);
  }
  const add=$('#group-add'), refresh=$('#group-refresh'), save=$('#group-save'), send=$('#group-test');
  const picker=$('#group-picker');
  const receipt=$('#group-receipt'), command=$('#group-command'), bind=$('#group-bind');
  const pending=new Map(), endpoint='/hub/api/mine?op=group-notices';
  const reviewed=$('#group-reviewed'), finish=$('#group-finish'), ongoing=new Set();
  let active=null, expiryTimer, confirming='';

  function pendingKey(app,group){
    return JSON.stringify(['group-notice-test',me.email||me.csrf,app,group]);
  }
  function pendingRecord(key){
    let stored=pending.get(key);
    if(!stored){try{stored=sessionStorage.getItem(key);}catch{}}
    if(!stored)return null;
    // 老版本只保存请求编号。它的投递结果仍然未知。
    return stored.startsWith('retry:')?{id:stored.slice(6),retryable:true}:{id:stored,retryable:false};
  }
  function remember(key,id,retryable=false){
    const stored=retryable?'retry:'+id:id;
    if(stored)pending.set(key,stored);else pending.delete(key);
    try{if(stored)sessionStorage.setItem(key,stored);else sessionStorage.removeItem(key);}catch{}
  }
  function selectedKey(){
    return active&&groupId?pendingKey(active.app,groupId):'';
  }
  function sync(){
    const canChoose=active?.enabled && !active.busy;
    drawSelect();
    picker.hidden=!active?.nativePicker;picker.disabled=!canChoose||picker.hidden;
    add.textContent=picker.hidden?'添加接收群':'用群口令添加';
    add.disabled=!canChoose;refresh.disabled=!!active?.busy;
    save.disabled=!canChoose||!groupId||groupId===active.defaultId;
    const key=selectedKey(), previous=key&&pendingRecord(key);
    const canEnd=canChoose&&previous&&!previous.retryable&&!ongoing.has(key);
    if(!canEnd||confirming!==key)confirming='';
    finish.hidden=!confirming;
    reviewed.hidden=!canEnd||!!confirming;
    send.disabled=!canChoose||!groupId||ongoing.has(key)||!!confirming;
    send.textContent=previous?(previous.retryable?'重试本次发送':'核对上次回执'):'发送测试消息';
  }
  function feedback(text='',tone=''){
    receipt.textContent=text;receipt.dataset.tone=tone;
  }
  function clearCommand(){
    clearTimeout(expiryTimer);bind.hidden=true;command.textContent='';
  }
  function resetChoices(){
    choices=[];groupId='';$('#group-default').textContent='';
  }
  async function request(context,body){
    const response=await fetch(endpoint+'&app='+encodeURIComponent(context.app),body?{
      method:'POST',headers:{'Content-Type':'application/json','X-CSRF':me.csrf},
      body:JSON.stringify({app:context.app,...body})
    }:{cache:'no-store'});
    const data=await response.json().catch(()=>({}));
    return {response,data};
  }
  async function load(context,notice=''){
    context.busy=true;context.enabled=false;const previous=groupId;
    sync();status.textContent='正在读取接收群…';
    try{
      const {response,data}=await request(context);
      if(active!==context)return;
      if(!response.ok||!data.ok||!Array.isArray(data.groups))throw Error(data.message||'群列表读取失败。');
      resetChoices();context.enabled=data.enabled===true;context.nativePicker=context.enabled&&data.native_picker===true;context.defaultId=data.default_id||'';
      if(!context.enabled){
        clearCommand();status.textContent='请联系超级管理员或站负责人开通此应用的群消息权限。';return;
      }
      const groups=new Map();
      for(const group of data.groups){if(typeof group.id==='string'&&group.id)groups.set(group.id,group.name||'未命名群');}
      const counts=new Map();
      for(const name of groups.values())counts.set(name,(counts.get(name)||0)+1);
      choices=[...groups].map(([value,name])=>({value,label:counts.get(name)>1?name+' · '+value:name}));
      groupId=groups.has(previous)?previous:groups.has(context.defaultId)?context.defaultId:'';
      const saved=choices.find(option=>option.value===context.defaultId);
      $('#group-default').textContent=saved?'默认通知群 · '+saved.label:'尚未设置默认通知群';
      if(context.known&&[...groups.keys()].some(id=>!context.known.has(id)))clearCommand();
      context.known=groups;
      status.textContent=notice||(groups.size?'':'你还没有给这个应用添加接收群。');
    }catch(error){
      if(active!==context)return;
      clearCommand();resetChoices();status.textContent=(error.message||'群列表读取失败。')+' 请点「重新获取」。';
    }finally{
      if(active===context){context.busy=false;sync();}
    }
  }
  $('#list').addEventListener('click',event=>{
    const entry=event.target.closest('[data-group-notices]');
    if(!entry)return;
    active={app:entry.dataset.groupNotices,enabled:false,busy:false,defaultId:''};
    clearCommand();resetChoices();feedback();
    $('#group-title').textContent=entry.closest('.row').querySelector('h3').textContent+' · 群通知';
    dialog.showModal(entry,$('#group-close'));load(active);
  });
  $('#group-close').onclick=()=>dialog.close();
  dialog.addEventListener('close',()=>{
    if(dialog.open)return;
    active=null;clearCommand();resetChoices();feedback();
  });
  refresh.onclick=()=>{if(active&&!active.busy)load(active);};
  const selectionChanged=()=>{confirming='';feedback();sync();};
  reviewed.onclick=()=>{
    confirming=selectedKey();sync();
    if(confirming)$('#group-continue').focus();
  };
  $('#group-continue').onclick=()=>{confirming='';sync();reviewed.focus();};
  $('#group-end').onclick=()=>{
    if(!confirming||confirming!==selectedKey()||ongoing.has(confirming))return;
    remember(confirming,'');confirming='';sync();
    feedback('已结束本次核对。下次发送测试消息会发起新的试发。');receipt.focus();
  };
  $('#group-copy').onclick=async()=>{
    if(!active||bind.hidden)return;
    const context=active;
    try{await navigator.clipboard.writeText(command.textContent);if(active===context)status.textContent='已复制口令。';}
    catch{if(active===context)status.textContent='请选择上方口令并手动复制。';}
  };

  async function act(action){
    const context=active,group=groupId;
    if(!context?.enabled||context.busy||(action!=='bind'&&!group))return;
    context.busy=true;sync();feedback();
    if(action==='bind')clearCommand();
    status.textContent=action==='bind'?'正在生成口令…':action==='default'?'正在保存默认群…':'正在等待钉钉回执…';
    const body={action};
    if(action!=='bind')body.group_id=group;
    const key=pendingKey(context.app,group);
    if(action==='test'){
      if(ongoing.has(key)){context.busy=false;sync();return;}
      ongoing.add(key);
      body.request_id=pendingRecord(key)?.id||Array.from(crypto.getRandomValues(new Uint8Array(16)),n=>n.toString(16).padStart(2,'0')).join('');
      remember(key,body.request_id);
    }
    try{
      const {response,data}=await request(context,body);
      const rejected=data.status==='failed'||(response.status>=400&&response.status<500&&data.status!=='unknown');
      const retryable=data.status==='failed'&&data.retryable===true;
      if(action==='test'){
        if(retryable)remember(key,body.request_id,true);
        else if(rejected||(response.ok&&data.status==='accepted'))remember(key,'');
      }
      if(active!==context)return;
      status.textContent='';
      if(action==='test'){
        if(response.ok&&data.status==='accepted')feedback('钉钉已受理，请到目标群查看。','good');
        else if(retryable)feedback('中枢确认这条消息尚未发出。'+(data.message||'可以重试本次发送。'),'warn');
        else if(rejected)feedback('已拒绝。'+(data.message||'请检查群消息权限和机器人状态。'),'bad');
        else feedback('结果未知。请先查看目标群，或核对上次回执。','warn');
        if(response.status===401||response.status===403)await load(context);
        return;
      }
      if(!response.ok||!data.ok){
        feedback(data.message||'操作未完成，请重新获取群列表。','bad');
        if(response.status===401||response.status===403)await load(context);
        return;
      }
      if(action==='default'){context.defaultId=group;await load(context,'默认通知群已保存。');return;}
      const seconds=Number(data.expires_in);
      if(typeof data.command!=='string'||!data.command||!Number.isFinite(seconds)||seconds<=0)throw Error();
      clearCommand();command.textContent=data.command;bind.hidden=false;
      $('#group-expiry').textContent='有效期 '+Math.ceil(seconds/60)+' 分钟，仅限本人使用。';
      status.textContent='口令已生成。';
      expiryTimer=setTimeout(()=>{if(active===context){clearCommand();status.textContent='口令已过期，可重新添加接收群。';}},seconds*1000);
    }catch{
      if(active!==context)return;
      status.textContent='';
      if(action==='test')feedback('结果未知。请先查看目标群，或核对上次回执。','warn');
      else feedback('没有收到操作结果，请重新获取群列表。','warn');
    }finally{
      if(action==='test')ongoing.delete(key);
      if(active===context)context.busy=false;
      sync();
    }
  }
  let sdkLoad;
  function pickerSDK(){
    if(window.dd)return Promise.resolve(window.dd);
    if(!sdkLoad)sdkLoad=new Promise((resolve,reject)=>{
      const script=document.createElement('script');
      script.src='https://g.alicdn.com/dingding/dingtalk-jsapi/3.0.25/dingtalk.open.js';
      const timeout=setTimeout(()=>reject(Error('钉钉选群组件加载超时，请重试。')),12000);
      script.onload=()=>{clearTimeout(timeout);window.dd?resolve(window.dd):reject(Error('钉钉选群组件不可用。'));};
      script.onerror=()=>{clearTimeout(timeout);reject(Error('钉钉选群组件加载失败，请重试。'));};
      document.head.append(script);
    }).catch(error=>{sdkLoad=null;throw error;});
    return sdkLoad;
  }
  function authorizePicker(dd,config){
    return new Promise((resolve,reject)=>{
      const timer=setTimeout(()=>reject(Error('钉钉网页授权超时，请重新打开「我的发布」。')),12000);
      dd.error(()=>{clearTimeout(timer);reject(Error('钉钉未授权此网页选群，请联系管理员核对应用的安全域名。'));});
      dd.config(config);
      dd.ready(()=>{clearTimeout(timer);resolve();});
    });
  }
  async function pickGroup(){
    const context=active;
    if(!context?.enabled||!context.nativePicker||context.busy)return;
    if(!/DingTalk/i.test(navigator.userAgent)&&(!window.dd?.env||window.dd.env.platform==='notInDingTalk')){
      feedback('请用企业钉钉打开中枢「我的发布」，再选择钉钉群。','warn');return;
    }
    context.busy=true;sync();feedback();status.textContent='正在打开钉钉选群…';
    let title='';
    try{
      const dd=await pickerSDK();
      const {response,data}=await request(context,{action:'picker_config',url:location.href.split('#')[0]});
      if(!response.ok||!data.ok)throw Error(data.message||'无法取得网页选群授权。');
      if(active!==context)return;
      await authorizePicker(dd,data.config);
      if(active!==context)return;
      const choice=await new Promise((resolve,reject)=>dd.biz.chat.chooseConversationByCorpId({
        corpId:data.config.corpId,isAllowCreateGroup:false,filterNotOwnerGroup:false,
        onSuccess:resolve,onCancel:()=>resolve(null),
        onFail:error=>/cancel|取消/i.test(String(error?.errorMessage||error?.errMsg||error?.message||error))
          ?resolve(null):reject(Error('钉钉未能打开选群窗口，请重试。'))
      }));
      if(active!==context)return;
      if(!choice){status.textContent='已取消选群。';return;}
      title=typeof choice.title==='string'?choice.title:'';
      if(!choice.chatId||!choice.openConversationId)throw Error('钉钉未返回完整群编号，请重新选择。');
      status.textContent='正在核验群成员和市场小邮差…';
      const result=await request(context,{action:'bind_selected',chat_id:choice.chatId,group_id:choice.openConversationId});
      if(active!==context)return;
      if(!result.response.ok||!result.data.ok)throw Error(result.data.message||'暂时无法确认是否添加成功，请重新获取群列表。');
      clearCommand();
      await load(context,'已添加接收群「'+result.data.name+'」。');
      if(active===context&&context.known?.has(choice.openConversationId))groupId=choice.openConversationId;
    }catch(error){
      if(active===context){
        status.textContent='';
        feedback((title?'已选「'+title+'」。':'')+(error.message||'选群失败，请重试。'),'warn');
      }
    }finally{if(active===context){context.busy=false;sync();}}
  }
  picker.onclick=pickGroup;
  add.onclick=()=>act('bind');save.onclick=()=>act('default');send.onclick=()=>act('test');
}
const STATE={draft:['idle','内测草稿'],pending:['wait','已提交，等管理员上架'],approved:['ok','已上架'],listed:['ok','已上架'],unlisted:['idle','已下架'],rejected:['bad','已退回']};
const SHARE_CLS={active:'ok',approved:'wait',applying:'wait',pending:'wait',revoking:'idle',rejected:'bad',failed:'bad',disabled:'bad',missing:'bad'};
const initialLoad=(async()=>{
  const r=await fetch('/hub/api/mine'); if(signal.aborted)return;if(r.status===401){location.reload();return}
  const s=await r.json();
  const apps=publications(s.apps);
  $('#title').textContent=`${s.name||s.email} · ${apps.length} 个项目`;
  if(s.can_publish||s.role==='admin'){
    const button=$('#getkey'), hint=$('#keyhint'), box=$('#keybox');
    const existingKeyHint='已领取。更换后旧钥匙立即失效。';
    let retry=false;

    $('#keycard').hidden=false;
    if(s.has_key){button.classList.add('renew');button.textContent='换一把新钥匙';hint.textContent=existingKeyHint;}
    function showKeyRetry(){
      retry=true;
      button.textContent='换一把新钥匙';
      hint.textContent='请再换一把，以最后一次成功显示的钥匙为准';
    }
    button.onclick=async()=>{
      if(button.disabled)return;
      button.disabled=true;
      try{
        if(s.has_key&&!retry&&!await HubComponents.confirm('更换发布钥匙？\n旧钥匙将立即失效。请在下次发布前更新本机配置。',true))return;
        box.hidden=true;
        box.replaceChildren();
        hint.textContent='正在获取新钥匙…';
        const r=await fetch('/hub/api/mine?op=mykey',{method:'POST',headers:{'X-CSRF':s.csrf}});
        const j=await r.json().catch(()=>null);
        if(!r.ok||!j?.ok||!j.key){
          if(r.status===408||r.status>=500||(r.ok&&j?.ok!==false))showKeyRetry();
          else hint.textContent=j?.message||'没有成功，请稍后再试';
          return;
        }
        const msg=`我的发布钥匙是 ${j.key}\n发布到公司服务器时，先读 ${MAIN}/hub/agents.md 照着做。`;
        box.innerHTML=`<p>钥匙<b>仅显示一次</b>，请保存在本机项目的 .env 文件中。</p><code>${esc(msg)}</code><button class="btn quiet" type="button" id="copykey">复制发布信息</button>`;
        const copy=$('#copykey');
        copy.onclick=()=>navigator.clipboard.writeText(msg).then(()=>{copy.textContent='已复制'});
        box.hidden=false;
        retry=false;
        s.has_key=true;
        button.classList.add('renew');
        button.textContent='换一把新钥匙';
        hint.textContent=existingKeyHint;
      }catch{showKeyRetry();}
      finally{button.disabled=false;}
    };
  }
  listen('click',async e=>{const k=e.target.closest('[data-relaykey]');if(!k)return;
    const r=await fetch('/hub/api/mine?op=relaykey',{method:'POST',headers:{'Content-Type':'application/json','X-CSRF':s.csrf},body:JSON.stringify({id:k.dataset.relaykey})});
    const j=await r.json().catch(()=>({}));if(!j.ok){await HubComponents.alert(j.message||'没有成功');return}
    const msg=`中转签名钥匙：MKT_RELAY_KEY=${j.key}\n请把它放进我电脑上那个程序的 .env，并按 hub_user 里的 verify_relay 验证每个请求。`;
    k.parentElement.outerHTML=`<div class="keybox"><p>复制给你的 AI（放进你电脑上程序的 .env）：</p><code>${esc(msg)}</code></div>`;});
  listen('click',async e=>{const b=e.target.closest('[data-self]');if(!b)return;
    if(b.dataset.self==='unlist'&&!await HubComponents.confirm('确定下架吗？主页上会看不到，数据还在。'))return;
    const restore=b.dataset.restore==='true';
    if(restore&&!await HubComponents.confirm('确定更新并重新上架吗？会用这份新版本恢复到原正式网址，保留原数据。'))return;b.disabled=true;
    try{
    const r=await fetch('/hub/api/mine?op=self',{method:'POST',headers:{'Content-Type':'application/json','X-CSRF':s.csrf},body:JSON.stringify({id:b.dataset.id,act:b.dataset.self,relist_confirm:restore})});
    const j=await r.json().catch(()=>({}));if(!j.ok){b.disabled=false;await HubComponents.alert(j.message||'没有成功');return}if(j.notification&&j.notification.status!=='accepted')await HubComponents.alert('操作已完成；'+j.notification.message);location.reload();}catch{b.disabled=false;await HubComponents.alert('没收到操作结果，请刷新查看，不要重复点击。')}});
  listen('click',async e=>{const b=e.target.closest('[data-submit]');if(!b)return;b.disabled=true;
    try{const r=await fetch('/hub/api/mine?op=submit',{method:'POST',headers:{'Content-Type':'application/json','X-CSRF':s.csrf},body:JSON.stringify({id:b.dataset.submit})});
    const j=await r.json().catch(()=>({}));if(!j.ok){b.disabled=false;await HubComponents.alert(j.message||'没有成功');return}location.reload();}catch{b.disabled=false;await HubComponents.alert('没收到提交结果，请刷新查看，不要重复点击。')}});
  // 项目共享申请，版本保留各自的部署状态。
  const shareRow=(x,lbl)=>(x?.shares||[]).length?`<div class="meta"><span>Share 素材库${lbl?'（'+lbl+'）':''}：</span>${x.shares.map(y=>`<span class="tag ${SHARE_CLS[y.state]||'idle'}" title="${esc(y.id)}">${esc(y.name)} · ${esc(y.text)}</span>`).join('')}</div>`:'';
  const dirRow=(x,lbl)=>(x?.directory||[]).length?`<div class="meta"><span>通讯录名单${lbl?'（'+lbl+'）':''}：</span>${x.directory.map(y=>`<span class="tag ${SHARE_CLS[y.state]||'idle'}" title="${esc(y.id)}">${esc(y.name)} · ${esc(y.text)}</span>`).join('')}</div>`:'';
  function draftStatus(draft){
    if(draft.personal)return '<span class="tag idle">个人使用</span><span>不展示在公司首页</span>';
    const [tone,label]=STATE[draft.status]||['idle',draft.status];
    return `<span>新版本</span><span class="tag ${tone}">${draft.status==='pending'?'已提交更新，等待审核':esc(label)}</span>`;
  }
  const software=group=>(group.live||group.draft).type==='download';
  let showSoftware=location.hash==='#software'||(!apps.some(g=>!software(g))&&apps.length>0);
  const tabs=$('#project-tabs');
  function permissionSummary(peers,app){
    const resources=peers.find(p=>['node','python'].includes(p.type))||app;
    const list=(items=[])=>{
      const pending=items.filter(x=>x.state==='pending').length;
      const waiting=items.filter(x=>x.state==='waiting_backend').length;
      const approved=items.filter(x=>['active','approved','applying','on'].includes(x.state)).length;
      const problem=items.find(x=>['failed','rejected','disabled','paused','revoking','missing'].includes(x.state));
      return waiting?waiting+' 项待补后台':problem?esc(HubProjects.labels[problem.state]):pending?pending+' 项审批中':approved?'已开通 '+approved+' 项':'未申请';
    };
    return '<section class="pj-summary"><div class="project-split"><strong>功能权限</strong><small>内测与正式共用</small></div>'+
      '<div class="pj-resources"><div>Share 素材库<small>'+list(resources.shares)+'</small></div>'+
      '<div>通讯录名单<small>'+list(resources.directory)+'</small></div>'+
      '<div>钉钉通知<small>'+list(Object.values(app.notice||{}).map(state=>({state})))+'</small></div></div>'+
      (resources.shares?.length||resources.directory?.length?'<details class="pj-states"><summary>权限明细</summary>'+
        shareRow(resources,'')+dirRow(resources,'')+'</details>':'')+'</section>';
  }
  function drawList(){
    const total=apps.filter(software).length;
    tabs.hidden=!apps.length;
    tabs.innerHTML=['应用','软件'].map((key,i)=>'<button type="button" data-type="'+i+'" aria-pressed="'+(!!i===showSoftware)+'">'+key+' <small>'+(i?total:apps.length-total)+'</small></button>').join('');
    const shown=apps.filter(g=>software(g)===showSoftware);
    renderMarkup($('#list'),shown.length?shown.map(({live,draft})=>{
      const a=live||draft,d=draft,personal=!!d?.personal,update=!!live&&!!d,ready=d&&!personal&&['draft','pending'].includes(d.status);
      const [cls,label]=!live&&personal?['idle','个人使用']:STATE[a.status]||['idle',a.status];
      const failedPersonal=personal&&d.status==='rejected';
      const action=update?(live.status==='unlisted'?'更新并重新上架':'更新正式版'):'上架到主页';
      const soft=a.type==='download';
      const url=soft?MAIN+'/software/?app='+encodeURIComponent(a.slug):MAIN+a.url;
      const version=(p,formal)=>{
        if(!p)return '';
        const title=formal?'正式版':personal?'个人版本':'内测版';
        const offline=formal&&p.status==='unlisted';
        const access=!formal&&p.status==='draft'?
          '<button class="btn quiet" type="button" data-personal="'+esc(p.id)+'" aria-haspopup="dialog">'+(personal?'转回内测草稿':'设为个人使用')+'</button>':
          formal&&s.super?'<button class="btn '+(offline?'quiet':'stop')+'" type="button" data-self="'+(offline?'relist':'unlist')+'" data-id="'+esc(p.id)+'">'+(offline?'重新上架原正式版':'下架')+'</button>':'';
        const link=offline||!formal&&failedPersonal?'':'<a href="'+esc(formal?url:MAIN+p.url)+'" target="_blank" rel="noopener" '+
          (formal?'':'data-open-draft="'+esc(p.id)+'"')+'>'+(formal?'正式网址':personal?'打开应用':update?'预览新版本':'内测预览')+' ↗</a>';
        return '<div><dt>'+title+' <b>'+esc(p.version||'')+'</b><small>'+(offline?'已下架':esc(when(p.updated_at||p.published_at)))+'</small></dt><dd>'+access+link+'</dd></div>';
      };
      const gallery=a.screenshots||[];
      const visual=soft?'<section class="pj-summary"><div class="project-split"><strong>'+(live?'正式版':'内测版')+'截图</strong><small>'+gallery.length+' / 5</small></div>'+
        '<div class="pj-pics">'+(gallery.length?gallery.map(pic=>'<img alt="'+(pic.illustration?'功能示意图':'软件截图')+'" src="'+esc(pic.url)+'">').join(''):
        '<button type="button" class="btn quiet" data-edit-project="'+esc(a.id)+'">＋ 添加截图</button>')+'</div></section>':permissionSummary([live,d].filter(Boolean),a);
      return `<article class="row developer-project" role="article"><div class="catalog-entry-main">
        <span class="developer-thumb" aria-hidden="true">${a.icon?'<img src="'+esc(a.icon)+'" alt="">':esc(a.name.slice(0,1))}</span>
        <div class="catalog-entry-copy"><h3>${esc(a.name)}</h3><span>${soft?'电脑软件':a.type==='relay'?'中转应用':'网页应用'} · ${esc(a.group)}</span></div>
        <span class="tag ${cls}">${esc(label)}</span></div>
        <p class="desc">${esc(a.desc)}</p>
        <dl class="developer-versions">${version(d,false)}${version(live,true)}</dl>
        ${!live&&personal?'<p class="meta">不展示在公司首页</p>':''}
        ${update?'<div class="meta">'+draftStatus(d)+'</div>':''}
        ${failedPersonal?'<div class="reason">个人版本需重新发布，请让 AI 以个人使用方式重新发布。'+esc(d.reason)+'</div>':
          d?.status==='rejected'&&d.reason?'<div class="reason">退回原因　'+esc(d.reason)+'<br>修改并重新发布后，可在这里再次提交。</div>':''}
        ${d?.relay_to?'<div class="submit"><span>中转到 '+esc(d.relay_to)+'，电脑上的程序需验证请求。</span><button class="btn quiet" type="button" data-relaykey="'+esc(d.id)+'">显示中转签名钥匙</button></div>':''}
        ${visual}
        <div class="pj-footer">
          <button class="btn link" type="button" data-edit-project="${esc(a.id)}">编辑信息</button>
          ${soft?(live?.status==='listed'?'<a href="'+esc(url)+'" target="_blank" rel="noopener">下载详情 ↗</a>':''):
            '<button class="btn link" type="button" data-access-project="'+esc(a.id)+'">申请权限</button>'+
            '<button class="btn link" type="button" data-group-notices="'+esc(a.id)+'" aria-haspopup="dialog">群通知</button>'}
          ${d?.status==='draft'&&!personal&&!s.super?'<button class="btn go" type="button" data-submit="'+esc(d.id)+'">'+(update?'提交更新':'提交上架')+'</button>':''}
          ${s.super&&ready?'<button class="btn go" type="button" data-self="approve" data-id="'+esc(d.id)+'" data-restore="'+(live?.status==='unlisted')+'">'+action+'</button>':''}
        </div></article>`;
    }).join(''):'<div class="empty"><strong>'+(apps.length?'还没有发布'+(showSoftware?'软件':'应用'):'还没有发布项目')+'</strong>'+
      (s.can_publish||s.role==='admin'?'查看右上角的「发布说明」，了解首次发布步骤。':'请联系管理员开通发布权限。')+'</div>');
  }
  tabs.addEventListener('click',e=>{
    const b=e.target.closest('button[data-type]');if(!b)return;
    showSoftware=b.dataset.type==='1';
    history.replaceState(history.state,'',location.pathname+location.search+(showSoftware?'#software':''));
    drawList();tabs.querySelector('[aria-pressed=true]').focus({preventScroll:true});
  },{signal});
  $('#list').addEventListener('click',e=>{
    const source=e.target.closest('[data-edit-project],[data-access-project]');
    if(!source)return;
    const editing=!!source.dataset.editProject;
    const app=s.apps.find(p=>p.id===(source.dataset.editProject||source.dataset.accessProject));
    if(!app)return;
    const peers=s.apps.filter(p=>p.slug===app.slug&&p.owner_slug===app.owner_slug);
    HubProjects[editing?'edit':'access']({app,peers,source,signal,resources:s.resources,async save(body){
      const r=await fetch('/hub/api/mine?op='+(editing?'metadata':'request-access'),{signal,method:'POST',
        headers:{'Content-Type':'application/json','X-CSRF':s.csrf},body:JSON.stringify(body)});
      const result=await r.json();
      if(!result.ok)throw Error(result.message||'保存失败，请刷新后再试。');
      if(!signal.aborted)location.reload();
    }});
  },{signal});
  drawList();setupGroupNotices(s);
  const dialog=$('#personal-dialog'), save=$('#personal-save'), cancel=$('#personal-cancel');
  let selection=null;
  $('#list').addEventListener('click',e=>{
    const button=e.target.closest('[data-personal]');
    if(!button)return;
    selection=apps.find(group=>group.draft?.id===button.dataset.personal);
    if(!selection)return;
    const restore=!!selection.draft.personal;
    $('#personal-title').textContent=restore?'转回内测草稿':'个人使用';
    $('#personal-description').textContent=restore?
      '转回后，符合原访问权限的同事可以通过内测链接打开这个版本。你可以再决定是否提交上架。':
      '不展示在公司首页。只有你和管理员能打开这个版本。'+(selection.live?'原正式版继续按现有设置使用。':'');
    $('#personal-error').textContent='';
    save.textContent=restore?'确认转回':'保存';
    dialog.showModal(button,cancel);
  });
  cancel.onclick=()=>dialog.close();
  dialog.addEventListener('cancel',e=>{if(save.disabled)e.preventDefault()});
  save.onclick=async()=>{
    if(!selection||save.disabled)return;
    const draft=selection.draft, restore=!!draft.personal, action=save.textContent;
    save.disabled=cancel.disabled=true;save.textContent='保存中…';
    try{
      const body=restore?{id:draft.id,personal:false}:{id:draft.id};
      const response=await fetch('/hub/api/mine?op=personal',{method:'POST',headers:{'Content-Type':'application/json','X-CSRF':s.csrf},body:JSON.stringify(body)});
      const result=await response.json();
      if(!response.ok||!result.ok){$('#personal-error').textContent=result.message||'未能保存，请刷新后重试。';return}
      draft.personal=!restore;
      dialog.close();drawList();
      $('#list').querySelector('[data-open-draft="'+CSS.escape(draft.id)+'"]')?.focus();
    }catch{$('#personal-error').textContent='没收到保存结果，请刷新查看。'}
    finally{save.disabled=cancel.disabled=false;save.textContent=action}
  };
})().catch(()=>{$('#list').innerHTML='<div class="empty">读取失败，请刷新重试；现有版本没有改变。</div>'});
HubTheme.holdFirstPaint(initialLoad);
});
