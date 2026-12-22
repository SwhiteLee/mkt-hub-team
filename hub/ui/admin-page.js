HubNavigation.register('admin', ({ main, query, signal }) => {
const listen = (event, action) => document.addEventListener(event, action, { signal });
const { Button, Descriptions, Drawer, Empty, Progress, Statistic, Table, Tabs } = antd;
const h = React.createElement;
const { mount, content, renderMarkup, upgrade, card } = HubComponents;
main.querySelectorAll('form, #pick-open, #pick-cancel, #pick-save, #pickq, #s-more + .hint + .panel .btn').forEach(upgrade);
main.querySelectorAll('.panel:not(.usage,.pickbox,.permwrap)').forEach(node=>{
  const panel=document.createElement('div');
  panel.className='hub-section-panel';
  node.replaceWith(panel);
  panel.append(node);
  card(panel);
});
function resourceTabs(id, listings, kind, prefix, label){
  const shell=query('#'+id), requests=kind+'-reqs-section', access=kind+'-access-section';
  const items=[{key:listings,label},{key:requests,label:'应用申请'},{key:access,label:'应用权限'}];
  function select(key){
    for(const item of items)query('#'+item.key).hidden=item.key!==key;
    mount(shell,h(Tabs,{activeKey:key,items,tabBarGutter:22,onChange:next=>{
      select(next);
      history.replaceState(history.state,'','#'+next);
    }}),true);
  }
  function follow(){
    const key=location.hash.slice(1);
    if(key.startsWith(prefix)){
      select(requests);
      requestAnimationFrame(()=>query('#'+CSS.escape(key))?.scrollIntoView({block:'start'}));
    }else if(items.some(item=>item.key===key))select(key);
    else if(key===shell.closest('[data-console-module]').dataset.consoleModule)select(listings);
  }
  window.addEventListener('hashchange',follow,{signal});
  select(listings);follow();
}
resourceTabs('share-tabs','shares-section','share','shares-requests-','素材库');
resourceTabs('directory-tabs','dirlists-section','dir','directory-requests-','名单');
const services=query('#other-service-links');
const serviceGlyphs=services.querySelector('#logrow')?['Bell','FileSearch','Login','Audit','Tool','Download']:['Login','Audit','Tool','Download'];
const serviceLinks=[...services.querySelectorAll('a')].map((link,index)=>({
  id:link.id, title:link.querySelector('h3').textContent, text:link.querySelector('.meta').textContent,
  href:link.getAttribute('href'), target:link.target, rel:link.rel, glyph:serviceGlyphs[index],
}));
function renderServices(canLog){
  mount(services,h(antd.Row,{gutter:[12,12]},...serviceLinks.filter(link=>canLog||!link.id).map(link=>
    h(antd.Col,{key:link.href,xs:24,md:12,lg:8},h(antd.Card,{size:'small',className:'hub-service-card'},
      h('div',{className:'catalog-entry-main'},h('span',{className:'catalog-icon'},HubIcon(link.glyph)),h('div',null,
        h('h3',null,link.title),h('p',null,link.text))),
      h(Button,{id:link.id||undefined,type:'link',href:link.href,target:link.target,rel:link.rel,'aria-label':'打开'+link.title,icon:HubIcon(link.target?'Link':'Right'),iconPosition:'end'},link.target?'新窗口打开':'进入'))))),true);
}
function renderResourceRows(node,html,first,splitActions=false){
  const markup=document.createElement('template');markup.innerHTML=html;
  const list=[...markup.content.children];
  if(!list.length||list[0].classList.contains('empty')){
    mount(node,h(Empty,{image:Empty.PRESENTED_IMAGE_SIMPLE,description:list[0]?.textContent}),true);
    return;
  }
  const columns=[{title:first,dataIndex:'details'}];
  if(splitActions)columns.push({title:'操作',dataIndex:'actions',width:190});
  const rows=list.map((entry,index)=>{
    const buttons=splitActions?entry.querySelector(':scope > .actions'):null;
    const actions=buttons?content(buttons.outerHTML):null;
    buttons?.remove();
    const details=content(entry.innerHTML);
    return {key:index,details,actions,attrs:Object.fromEntries([...entry.attributes].filter(attr=>attr.name.startsWith('data-')||attr.name==='id').map(attr=>[attr.name,attr.value]))};
  });
  mount(node,h(Table,{columns,dataSource:rows,size:'small',pagination:false,rowKey:'key',
    onRow:row=>({className:'resource-entry',...row.attrs}),className:'resource-table',tableLayout:'fixed'}),true);
}
const CSRF=main.dataset.csrf;
const MAIN=document.getElementById('hub-page-header')?.dataset.mainOrigin || location.origin;
const $=query, esc=s=>String(s??'').replace(/[&<>"']/g,c=>({'&':'&amp;','<':'&lt;','>':'&gt;','"':'&quot;',"'":'&#39;'}[c]));
const toast=$('#toast');let tt;
function say(t,long){toast.textContent=t;toast.classList.add('show');clearTimeout(tt);tt=setTimeout(()=>toast.classList.remove('show'),long?8000:2800)}
const icon=n=>`<svg><use href="#i-${n}"/></svg>`;
const publication=a=>{const stamp=v=>!Number.isFinite(new Date(v*1000).getTime())?'时间未记录':new Intl.DateTimeFormat('zh-CN',{timeZone:'Asia/Shanghai',year:'numeric',month:'2-digit',day:'2-digit',hour:'2-digit',minute:'2-digit',hour12:false}).format(new Date(v*1000))+' 北京时间';return a.updated_at?'更新 '+stamp(a.updated_at):a.first_published_at?'发布 '+stamp(a.first_published_at):a.published_at?'最近发布/更新 '+stamp(a.published_at):'发布时间未记录';};
const when=s=>{if(!s)return'';const d=new Date(s*1000),t=new Date();const hm=d.toTimeString().slice(0,5);
  if(d.toDateString()===t.toDateString())return'今天 '+hm;const y=new Date(t-864e5);if(d.toDateString()===y.toDateString())return'昨天 '+hm;return(d.getMonth()+1)+'月'+d.getDate()+'日 '+hm};
const relayTag=a=>{const r=a.relay;if(!r)return'';
  const where=r.who==='publisher'?`（${esc(a.owner_name)}发布时用的电脑）`:'（不是发布者发布时用的电脑）';
  if(r.state==='unconfirmed')return `<span class="tag bad">可能是中转应用：会连到 ${esc(r.host||'')}</span><button class="link" data-act="relay-yes">是中转</button><button class="link" data-act="relay-no">不是</button>`;
  return `<span class="tag idle">中转应用 · 程序在 ${esc(r.host||'')}${where} · 它的更新不经过你审核</span>`;};
const LV={edit:'能操作',view:'只读',none:'不能用'};
const permText=a=>{const p=a.perm||{default:'edit',users:{}},n=Object.keys(p.users).length;return `其他人默认${LV[p.default]}`+(n?`，${n} 人单独设置`:'')};
let extraUsers=[],extraDepts=[],lastState=null;
let permOpen=new Set();
// 这个人在表里单独设过的话，提示一下（单独设置优先于部门）
const permissionKind=app=>app.type==='fixed'?'fixed':'app';
const permissionName=app=>app.name+(app.type==='fixed'?'（固定入口）':'（应用 · '+app.slug+'）');
function permOf(email){const apps=[...(lastState.fixed_perm_apps||[]),...lastState.apps.filter(a=>a.stage==='live')];const own=apps.filter(a=>a.perm&&a.perm.users&&a.perm.users[email]);return own.length?`<span class="fixed">个人单独设过：${own.map(a=>esc(permissionName(a))+' '+LV[a.perm.users[email]]).join('、')}</span>`:'';}
function renderPerm(s){keepOpen('#perm',()=>drawPerm(s));}
function revealPermission(heading){
  if(!heading?.offsetWidth||signal.aborted)return;
  // 只横移权限表，保留上方的“应用权限”标签；固定首列的实际宽度随屏幕和字体变化。
  const view=heading.closest('.ant-table-content');
  const cell=heading.closest('th');
  const subject=cell.parentElement.firstElementChild.getBoundingClientRect();
  const target=cell.getBoundingClientRect();
  const right=view.getBoundingClientRect().left+view.clientWidth;
  view.scrollLeft+=(target.left+target.right-subject.right-right)/2;
}
const permissionSize=new ResizeObserver(()=>{
  const focused=document.activeElement;
  if(focused?.matches('#perm [data-perm-app]'))revealPermission(focused);
});
permissionSize.observe($('#perm'));
signal.addEventListener('abort',()=>permissionSize.disconnect(),{once:true});
function drawPerm(s){
  const apps=[...(s.fixed_perm_apps||[]),...s.apps.filter(a=>a.stage==='live'&&a.type!=='download'&&a.status!=='removed')];
  const users=[...s.users];extraUsers.forEach(e=>{if(!users.some(u=>u.email===e))users.push({email:e,name:'',admin:false})});
  const depts=[...(s.perm_depts||[])];extraDepts.forEach(d=>{if(!depts.some(x=>x.id===d.id))depts.push(d)});
  const rows=apps.length?[{key:'default',label:'其他所有人',summary:'未单独设置的部门和人员',kind:'default'},
    ...depts.flatMap(d=>{
      const entry={key:'dept-'+d.id,label:d.name.split(' / ').pop(),dept:d.id,
        summary:d.name+' · 含下面的小组'+(T&&T.total[d.id]!=null?` · ${T.total[d.id]} 人`:''),kind:'dept'};
      if(!permOpen.has(d.id))return [entry];
      const html=T?(T.total[d.id]?deptTree(d.id,p=>`<div class="mem"><span class="nm"><b>${esc(p.name)}</b> <small>${esc(p.email)}</small></span>${permOf(p.email)}</div>`)
        :'<div class="mem note">这个部门现在没有人</div>'):'<div class="mem note">正在读取…</div>';
      return [entry,{key:'members-'+d.id,kind:'members',html}];
    }),...users.map(u=>({key:u.email,label:u.name||u.email.split('@')[0],summary:u.email,email:u.email,admin:u.admin,kind:'user'}))]:[];
  const columns=[{title:h('div',null,'部门 / 人员',h('small',{className:'permission-swipe'},'滑动切换应用')),
    width:'clamp(112px, 32vw, 210px)',render:(_,row)=>row.kind==='members'
    ? {children:h('div',{className:'members'},...content(row.html)),props:{colSpan:apps.length+1}}
    : h('div',{className:'permission-subject'},h('b',null,row.label),h('small',null,row.summary),
      row.kind==='dept'&&h(Button,{type:'link',size:'small','data-act':'perm-who','data-dept':row.dept,
        'aria-expanded':permOpen.has(row.dept)},permOpen.has(row.dept)?'收起':'查看成员'))},
    ...apps.map(app=>({key:permissionKind(app)+':'+app.id,width:136,title:h('div',{'data-perm-app':app.id,'data-perm-kind':permissionKind(app),tabIndex:-1},app.name,h('small',null,app.type==='fixed'?'主页固定入口':app.owner_name+' 发布')),
      render:(_,row)=>{
        if(row.kind==='members')return {props:{colSpan:0}};
        if(row.admin||row.email&&row.email===app.owner_email)return h(antd.Tag,null,row.admin?'管理员 · 能操作':'作者 · 能操作');
        const value=row.kind==='default'?app.perm.default:row.kind==='dept'?app.perm.depts[String(row.dept)]||'':app.perm.users[row.email]||'';
        return h(antd.Select,{value,size:'small',className:'permission-select lv-'+(value||'inherit'),
          'aria-label':row.label+' · '+permissionName(app)+'权限',options:[
            ...(row.kind==='default'?[]:[{value:'',label:'继承设置'}]),
            ...Object.entries(LV).map(([value,label])=>({value,label})),
          ],onChange:next=>savePermission(app,row,next)});
      }})),
  ];
  mount($('#perm'),h(Table,{dataSource:rows,columns,rowKey:'key',size:'small',pagination:false,scroll:{x:'max-content'},
    locale:{emptyText:'暂无可设置权限的应用。'}}),true);
}
async function savePermission(app,row,value){
  const p={default:app.perm.default,users:{...app.perm.users},depts:{...app.perm.depts}};
  if(row.kind==='dept'){if(value)p.depts[row.dept]=value;else delete p.depts[row.dept];}
  else if(row.kind==='default')p.default=value;
  else if(value)p.users[row.email]=value;else delete p.users[row.email];
  const result=await act({act:'set_perm',id:app.id,target_type:permissionKind(app),default:p.default,users:p.users,depts:p.depts});
  if(result)say('已保存：'+permissionName(app));
  load();
}
const gb=b=>b>=1e12?(b/1e12).toFixed(1)+' TB':(b/1e9).toFixed(b>=1e10?0:1)+' GB';

async function act(body,uncertainMessage){
  const r=await fetch('/admin/api/action',{method:'POST',headers:{'Content-Type':'application/json','X-CSRF':CSRF},body:JSON.stringify(body)});
  const j=await r.json().catch(()=>null);
  if(!r.ok||!j?.ok){
    const uncertain=r.status===408||r.status>=500||(r.ok&&j?.ok!==false);
    say((uncertain&&uncertainMessage)||j?.message||'没有成功，请稍后再试');
    return null;
  }
  if(j.notification&&j.notification.status!=='accepted'){j.message+='；'+j.notification.message;j.warn=true;}
  return j;
}
async function load(){
  const r=await fetch('/admin/api/state'); if(signal.aborted)return;if(r.status===401){location.reload();return}
  const s=await r.json();if(signal.aborted)return;
  HubAccount.updateNavigation(s.navigation, Object.fromEntries(s.fixed.map(a=>[a.path,
    {name:a.name,desc:a.desc,category:a.group,image:a.icon,in_nav:!!a.in_nav}])));
  render(s);
  document.dispatchEvent(new Event('hub:console-content'));
}
let login={depts:[],users:[]};
function keepOpen(sel,draw){const open=new Set([...main.querySelectorAll(sel+' details.sub[open]')].map(d=>d.dataset.d));draw();open.forEach(id=>{const d=main.querySelector(`${sel} details.sub[data-d="${id}"]`);if(d)d.open=true});}
function renderLogin(L){keepOpen('#login',()=>drawLogin(L));}
function drawLogin(L){
  login=L;
  $('#login-count').textContent=L.total!=null?`现在 ${L.total} 人能登录`:L.loading?'正在读取钉钉通讯录…':'';
  const m=$('#login-mode');
  m.hidden=L.mode==='on';
  m.innerHTML=!L.ready?'钉钉尚未接入，名单暂未生效。':'目前仍使用 Bole Auth。切换到钉钉登录后，名单自动生效。';
  const online=new Set(L.online||[]),blocked=new Set((L.blocked||[]).map(b=>b.email));
  const rows=[...L.depts.map(d=>{const open=expanded.has(d.id);return `<div class="person" data-dept="${d.id}"><div><h3 style="margin:0;font-size:16px"><span class="kind">部门</span>${esc(d.name)}</h3>
      <div class="meta">${d.count!=null?`<span class="num">${d.count} 人</span>`:''}<span>含下级部门</span></div></div>
      <div class="actions"><button class="btn quiet" data-act="login-expand" aria-expanded="${open}">${open?'收起':'查看成员'}</button><button class="btn quiet" data-act="login-rm">移出</button></div>
      ${open?`<div class="members">${membersHTML(d.id,online,blocked)}</div>`:''}</div>`}),
    ...L.users.map(u=>`<div class="person" data-user="${esc(u.email)}"><div><h3 style="margin:0;font-size:16px"><span class="kind">个人</span>${esc(u.name||u.email.split('@')[0])}</h3>
      <div class="meta"><span>${esc(u.email)}</span>${online.has(u.email)?'<span class="tag ok">在线</span>':''}</div></div>
      <div class="actions"><button class="btn quiet" data-act="login-rm">移出</button></div></div>`),
    ...(L.blocked||[]).map(b=>`<div class="person" data-email="${esc(b.email)}"><div><h3 style="margin:0;font-size:16px"><span class="kind kicked">已禁止登录</span>${esc(b.name||b.email.split('@')[0])}</h3>
      <div class="meta"><span>${esc(b.email)}</span><span>即使所属部门已开通，仍无法登录</span></div></div>
      <div class="actions"><button class="btn quiet" data-act="unblock">恢复</button></div></div>`)];
  renderMarkup($('#login'),rows.join('')||'<div class="empty"><strong>尚未添加部门或人员</strong>选择部门或人员并保存后，即可开放钉钉登录。</div>');
}
// 名单里的部门展开看人：每个人可以单独踢出
let expanded=new Set();
// 部门里有谁：先列直接在这个部门的人，下面每个小组可以点开（显示人数）
function deptTree(id,personRow,first){
  const byName=(a,b)=>a.name.localeCompare(b.name,'zh');
  const mem=(T.members[id]||[]).slice().sort(first||byName);
  const kids=(T.kids[id]||[]).filter(k=>T.total[k.id]);
  return mem.map(personRow).join('')+kids.map(k=>`<details class="sub" data-d="${k.id}"><summary><span class="nm"><b>${esc(k.name)}</b></span><span class="cnt num">${T.total[k.id]} 人</span></summary><div class="subbody">${deptTree(k.id,personRow,first)}</div></details>`).join('');
}
function membersHTML(id,online,blocked){
  if(!T)return '<div class="mem note">正在读取…</div>';
  if(!T.total[id])return '<div class="mem note">这个部门现在没有人</div>';
  const admins=new Set(((lastState&&lastState.admins)||[]).map(a=>a.email));
  const row=p=>`<div class="mem" data-email="${esc(p.email)}"><span class="nm"><b>${esc(p.name)}</b> <small>${esc(p.email)}</small></span>
    ${online.has(p.email)?'<span class="tag ok">登录着</span>':''}
    ${admins.has(p.email)?'<span class="fixed">管理员</span>':blocked.has(p.email)?'<span class="tag bad">已禁止登录</span><button class="btn quiet sm" data-act="unblock">恢复</button>':'<button class="btn stop sm" data-act="kick">禁止登录</button>'}</div>`;
  return deptTree(id,row,(a,b)=>(online.has(b.email)-online.has(a.email))||a.name.localeCompare(b.name,'zh'));
}
async function ensureTree(){
  if(T)return true;
  const r=await fetch('/admin/api/tree');const j=await r.json().catch(()=>({}));
  if(!j.ok){say(j.message||'读不到通讯录，请稍后再试');return false}
  T=buildTree(j);return true;
}
async function saveLogin(depts,users,msg){
  const j=await act({act:'set_login',depts,users});
  if(j){renderLogin(j.login);say(j.warn?j.message:msg,j.warn)}
}
// ---- 下拉多选：部门树（点 ▸ 展开下级部门和人），勾选部门 = 包括它下面所有人
let T=null,sel=null,openSet=new Set([1]);
function buildTree(j){
  const byId={},kids={},members={};
  j.depts.forEach(d=>{byId[d.id]=d;if(d.parent!=null)(kids[d.parent]??=[]).push(d)});
  Object.values(kids).forEach(l=>l.sort((a,b)=>a.name.localeCompare(b.name,'zh')));
  j.people.forEach(p=>p.depts.forEach(d=>(members[d]??=[]).push(p)));
  const total={};
  j.people.forEach(p=>{const seen=new Set();p.depts.forEach(d=>{for(let i=0;d!=null&&byId[d]&&i<15;i++){seen.add(d);d=byId[d].parent}});seen.forEach(d=>total[d]=(total[d]||0)+1)});
  return {byId,kids,members,total,people:j.people};
}
const under=(d,set)=>{for(let i=0;d!=null&&i<15;i++){if(set.has(d))return true;d=T.byId[d]?T.byId[d].parent:null}return false};
const deptCovered=id=>{const p=T.byId[id]&&T.byId[id].parent;return p!=null&&under(p,sel.d)};
const personCovered=p=>p.depts.some(d=>under(d,sel.d));
const path=id=>{const n=[];let d=id;for(let i=0;d!=null&&d!==1&&T.byId[d]&&i<10;i++){n.unshift(T.byId[d].name);d=T.byId[d].parent}return n.join(' / ')||'全公司'};
function drawTree(){
  const query=$('#pickq').value.trim().toLowerCase(), box=$('#tree');
  const checked=[];
  const person=(p,scope,summary)=>{
    const key='u:'+scope+':'+p.email, covered=personCovered(p);
    if(covered||sel.u.has(p.email))checked.push(key);
    return {key,email:p.email,disableCheckbox:covered,title:h('span',{className:'tree-entry',title:covered?'所在部门已经选了':''},
      p.name,h('small',null,summary||p.email))};
  };
  const department=(d,search=false)=>{
    const key='d:'+d.id,covered=deptCovered(d.id);
    if(covered||sel.d.has(d.id))checked.push(key);
    return {key,department:d.id,disableCheckbox:covered,title:h('span',{className:'tree-entry',title:covered?'上级部门已经选了':''},
      search?path(d.id):d.name,h('small',null,(T.total[d.id]||0)+' 人')),
      children:search?undefined:[...(T.kids[d.id]||[]).map(child=>department(child)),
        ...(T.members[d.id]||[]).map(p=>person(p,d.id))]};
  };
  const treeData=query?[...Object.values(T.byId).filter(d=>d.id!==1&&d.name.toLowerCase().includes(query)).slice(0,40)
    .map(d=>department(d,true)),...T.people.filter(p=>p.name.toLowerCase().includes(query)||p.email.includes(query)).slice(0,40)
    .map(p=>person(p,'search',p.depts.length?path(p.depts[0]):''))]:[department(T.byId[1])];
  mount(box,treeData.length?h(antd.Tree,{treeData,checkable:true,checkStrictly:true,selectable:false,
    checkedKeys:checked,expandedKeys:[...openSet].map(id=>'d:'+id),height:280,'aria-label':'公司部门和同事',
    onExpand:keys=>{openSet.clear();keys.forEach(key=>openSet.add(Number(key.slice(2))));drawTree();},
    onCheck:(_,details)=>{
      const node=details.node,items=node.department==null?sel.u:sel.d,id=node.department??node.email;
      if(details.checked)items.add(id);else items.delete(id);drawTree();
    },
  }):h(Empty,{image:Empty.PRESENTED_IMAGE_SIMPLE,description:'没找到。换个字试试。'}),true);
  const n=T.people.filter(p=>sel.u.has(p.email)||personCovered(p)).length;
  $('#picksum').textContent=`已选 ${sel.d.size} 个部门和 ${sel.u.size} 名个人，共 ${n} 人`;
}
async function openPicker(){
  const box=$('#pickbox'),btn=$('#pick-open');
  if(!box.hidden){box.hidden=true;btn.setAttribute('aria-expanded','false');return}
  box.hidden=false;btn.setAttribute('aria-expanded','true');
  sel={d:new Set(login.depts.map(x=>x.id)),u:new Set(login.users.map(x=>x.email))};
  if(!T){$('#tree').innerHTML='<div class="note">正在读取公司钉钉通讯录…</div>';
    const r=await fetch('/admin/api/tree');const j=await r.json().catch(()=>({}));
    if(!j.ok){$('#tree').innerHTML=`<div class="note">${esc(j.message||'读不到通讯录，请稍后再试')}</div>`;return}
    T=buildTree(j);}
  drawTree();
}
$('#pick-open').addEventListener('click',openPicker);
$('#pick-cancel').addEventListener('click',()=>{$('#pickbox').hidden=true;$('#pick-open').setAttribute('aria-expanded','false')});
$('#pick-save').addEventListener('click',async()=>{
  if(!sel)return;
  const j=await act({act:'set_login',depts:[...sel.d],users:[...sel.u]});
  if(j){renderLogin(j.login);say(j.message,j.warn);$('#pickbox').hidden=true;$('#pick-open').setAttribute('aria-expanded','false')}
});
$('#pickq').addEventListener('input',()=>T&&drawTree());
function resourceReviewLinks(app, draft){
  if (![app,draft].some(v=>['python','node'].includes(v?.type)||v?.shares?.length||v?.directory?.length)) return '';
  const links = [['shares','素材库','s-share'], ['directory','通讯录','s-dir']].map(([field,label,section])=>{
    const pending = [draft,app].find(version=>version?.[field]?.some(request=>request.state==='pending'));
    const request = pending || [app,draft].find(version=>version?.[field]?.some(x=>!x.direct));
    if(!request&&[app,draft].some(v=>v?.[field]?.some(x=>x.direct))){
      return `<a class="link" href="#${field==='shares'?'share':'dir'}-access-section">${label}权限</a>`;
    }
    const target = request ? `${field}-requests-${request.id}` : section;
    return `<a class="link" href="#${esc(target)}">${label}${request?'审批':'（未申请）'}</a>`;
  });
  return `<div class="meta">${links.join('')}</div>`;
}
function projectTable(node, rows, label, dateColumn, empty) {
  const draftOnly=node.id==='drafts',listed=node.id==='live';
  const fields = [
    ['项目','info'], ['发布者','owner','10%'], ['状态','status','11%'],
    ...draftOnly?[]:[['正式版本','live','12%']], ...listed?[]:[['内测版本','draft','12%']],
    [dateColumn,'date','12%'], ['操作','actions',listed?'27%':'25%'],
  ];
  const columns = fields.map(([title,dataIndex,width],index)=>({
    title,dataIndex,width,
    className:index===0?'project-name':dataIndex==='actions'?'operations':'project-meta',
    render(value,row) {
      if(row.group || row.fixed){
        const heading=row.fixed||h('strong',null,row.group);
        return {children:index===0?heading:null,props:{colSpan:index===0?fields.length:0}};
      }
      if(index===0&&row.id){
        const versions=fields.slice(3,-1);
        return h(React.Fragment,null,value,h('dl',{className:'version-summary'},
          ...versions.flatMap(([label,key])=>[h('dt',{key:key+'-label'},label),h('dd',{key},row[key])])));
      }
      return value;
    },
  }));
  mount(node,h(Table,{
    dataSource:rows,columns,rowKey:'key',size:'middle',pagination:false,tableLayout:'fixed',
    className:'project-table',
    'aria-label':label,locale:{emptyText:h(Empty,{image:Empty.PRESENTED_IMAGE_SIMPLE,description:empty})},
    onRow:row=>row.fixed?{className:'project-fixed'}:row.group?{className:'project-group'}:{className:'row','data-id':row.id||undefined},
  }),true);
}
function projectRow(id, info, owner, status, live, draft, date, actions) {
  const statusNode=content(status);
  return { key:id, id, info:h('div',null,...content(info),
    h('div',{className:'meta project-summary'},...statusNode,h('span',null,owner))),
    owner:owner||'—',status:statusNode,live:live||'—',draft:draft||'—',date:date||'—',actions:content(actions) };
}
function projectTitle(app) {
  const description=app.group || (app.type==='download'?'电脑软件':app.type==='relay'?'中转应用':'网页应用');
  return `<div class="project-title"><span class="project-tile" data-type="${esc(app.type||'')}">${app.icon?'<img alt="" src="'+esc(app.icon)+'">':''}</span>
    <span><h3><button class="link project-detail" type="button" data-act="inspect">${esc(app.name)}</button></h3>
      <small class="table-sub">${esc(description)}</small></span></div>`;
}
function projectDrawer(app) {
  const versions = [
    ['项目类型',app.type==='download'?'电脑软件':app.type==='relay'?'中转应用':'网页应用'],
    ['发布者',app.owner_name],['说明',app.desc],['正式版本',app.stage==='live'?versionLabel(app.version,app.published_at):versionLabel(app.live_version,app.live_published_at)],
    ['最近变动',publication(app)],['退回原因',app.reason],
  ].filter(([,text])=>text);
  const close=()=>mount($('#project-drawer'),h(Drawer,{open:false,title:app.name}),true);
  mount($('#project-drawer'),h(Drawer,{open:true,width:'min(100vw, 560px)',rootClassName:'hub-project-drawer',title:app.name,onClose:close,
    extra:h(Button,{href:MAIN+app.url,target:'_blank',rel:'noopener',type:'primary'},'打开项目')},
    h(Descriptions,{size:'small',column:1,items:versions.map(([label,children])=>({key:label,label,children}))})),true);
}
function previewButton(a) {
  return `<a class="btn link" href="${esc(MAIN+a.url)}" target="_blank" rel="noopener">预览</a>`;
}
function publishButton(a, label) {
  return `<button class="btn go" type="button" data-act="approve">${a.live_status?(a.live_status==='unlisted'?'更新并重新上架':'更新'):label}</button>`;
}
const versionLabel=(value, timestamp)=>value||when(timestamp);
let liveKind='apps';
const liveTabs=()=>mount($('#live-tabs'),h(Tabs,{activeKey:liveKind,
  items:[{key:'apps',label:'应用'},{key:'software',label:'软件'}],
  onChange:value=>{liveKind=value;liveTabs();if(lastState)renderLive(lastState);},
}));
liveTabs();
function renderLive(s){
  const live=s.apps.filter(a=>a.stage==='live'&&a.status!=='removed');
  const draftsByApp=new Map(s.apps.filter(a=>a.stage==='lab'&&a.status!=='removed').map(a=>[`${a.owner_email}|${a.slug}`,a]));
  const fixed=s.fixed.filter(f=>!f.hidden);
  const software=liveKind==='software';
  const groups=new Map();
  for(const app of live){
    if((app.type==='download')!==software)continue;
    const group=app.group==='同事的工具'?'团队工具':app.group||'其他';
    if(!groups.has(group))groups.set(group,[]);
    groups.get(group).push(app);
  }
  const fixedRows=software?[]:fixed;
  const listed=live.filter(a=>(a.type==='download')===software&&a.status==='listed').length;
  $('#live-count').textContent=(listed+fixedRows.length)+' 个';
  const rows=[];
  for(const group of [...groups.keys()].sort()){
    rows.push(...groups.get(group).map(a=>{
      const draft=draftsByApp.get(`${a.owner_email}|${a.slug}`);
      const status=a.status==='listed'?'<span class="tag ok">已上架</span>':'<span class="tag idle">已下架</span>';
      const info=`${projectTitle(a)}<div class="meta">
        ${draft&&draft.status!=='approved'?'<span class="tag update">有新内测版 '+esc(draft.version||'')+'</span>':''}
        ${a.in_nav&&!software&&a.status==='listed'?'<span class="tag update">已上导航</span>':''}
        <span>${esc(publication(a))}</span>${a.status==='listed'?`<a href="${esc(MAIN+(software?'/software/?app='+encodeURIComponent(a.slug):a.url))}" target="_blank" rel="noopener">正式网址</a>`:''}
        ${a.type==='download'?'<span>公司网络里都能下载</span>':`<span>${permText(a)}</span>`}
        ${relayTag(a)}${a.relay&&a.changed_at?`<span class="tag idle">发布者电脑上的程序 ${when(a.changed_at)} 有变化</span>`:''}
        ${a.status==='listed'&&a.health&&!a.health.ok?`<span class="tag bad">打不开（${when(a.health.since)} 开始）</span>`:''}</div>
        ${resourceReviewLinks(a,draft)}`;
      const actions=`<div class="actions"><button class="btn quiet" type="button" data-act="metadata-open">编辑信息</button>
        ${a.type==='download'?'':'<button class="btn quiet" type="button" data-act="perm">权限</button>'}
        ${a.status==='listed'?`<button class="btn stop" data-act="unlist">${icon('down')}下架</button>`:
          `<button class="btn" data-act="relist">${icon('up')}重新上架</button><button class="btn stop" data-act="delete">删除</button>`}</div>
        <div class="perm" hidden><p class="hint">每行一个公司邮箱。留空 = 所有能扫码登录的人都能用。作者和管理员始终能用。</p>
          <textarea rows="4" aria-label="能用的人">${esc(a.allow.join('\n'))}</textarea>
          <div class="actions"><button class="btn quiet" data-act="perm-cancel">取消</button><button class="btn go" data-act="perm-save">保存</button></div></div>`;
      return projectRow(a.id,info,a.owner_name,status,versionLabel(a.version,a.published_at),versionLabel(draft?.version,draft?.published_at),
        when(a.updated_at||a.published_at),actions);
    }));
  }
  for(const a of fixedRows){
    const info=projectTitle(a)+'<div class="meta">'+(a.in_nav?'<span class="tag update">已上导航</span>':'')+
      '<a href="'+esc(MAIN+a.url)+'" target="_blank" rel="noopener">打开入口</a></div>';
    rows.push(projectRow(a.id,info,'中枢','<span class="tag idle">固定入口</span>','常驻','','',
      '<div class="actions"><button class="btn quiet" data-act="metadata-open">编辑信息</button>'+
       '<button class="btn quiet" data-act="perm" data-perm-kind="fixed">权限</button></div>'));
  }
  projectTable($('#live'),rows,'已上架项目','最近变动','还没有该类型的项目');
}
function render(s){
  lastState=s;renderPerm(s);if(s.login)renderLogin(s.login);
  renderServices(s.can_log);
  const drafts=s.apps.filter(a=>a.stage==='lab'&&(a.status==='draft'||a.status==='rejected')).sort((a,b)=>b.published_at-a.published_at);
  $('#draft-count').textContent=drafts.length+' 个';
  projectTable($('#drafts'),drafts.map(a=>{
    const status=a.personal?'<span class="tag idle">个人使用</span><span>不展示在公司首页</span>':
      a.status==='draft'?'<span class="tag idle">未提交</span>':'<span class="tag bad">已退回</span>';
    const info=`${projectTitle(a)}<p class="desc">${esc(a.desc)}</p>`;
    const actions=`<div class="actions">${previewButton(a)}${!a.personal&&a.status==='draft'?publishButton(a,'直接上架'):''}
      <button class="btn stop" type="button" data-act="delete">删除</button></div>`;
    return projectRow(a.id,info,a.owner_name,status,versionLabel(a.live_version,a.live_published_at),
      versionLabel(a.version,a.published_at),when(a.updated_at||a.published_at),actions);
  }),'内测区','最近变动','暂无内测项目');

  const wait=s.apps.filter(a=>a.stage==='lab'&&!a.personal&&a.status==='pending').sort((a,b)=>b.published_at-a.published_at);
  $('#title').textContent=wait.length?`${wait.length} 个项目待审核`:'暂无待审核项目';
  $('#wait-count').textContent=wait.length+' 个';
  projectTable($('#wait'),wait.map(a=>{
    const status=a.live_status?'<span class="tag update">待更新</span>':'<span class="tag wait">待上架</span>';
    const info=`${projectTitle(a)}<p class="desc">${esc(a.desc)}</p>
      ${a.live_status?`<p class="desc">更新后保留原网址和数据。${a.live_status==='unlisted'?'原正式版已下架。':''}</p>`:''}`;
    const actions=`<div class="actions">${previewButton(a)}<button class="btn quiet" type="button" data-act="ask">退回</button>
      ${publishButton(a,'上架')}</div>
      <div class="reason"><label>退回原因<input type="text" placeholder="请说明需要修改的内容" aria-label="退回原因" required></label>
        <button class="btn quiet" type="button" data-act="cancel">取消</button>
        <button class="btn stop" type="button" data-act="reject">确认退回</button></div>`;
    return projectRow(a.id,info,a.owner_name,status,versionLabel(a.live_version,a.live_published_at),
      versionLabel(a.version,a.published_at),when(a.submitted_at||a.published_at),actions);
  }),'审核上架','提交时间','暂无待审核项目');
  renderLive(s);

  const u=s.usage||{}, backup=u.backup||{};
  const meters=[['内存',u.mem],['系统盘',u.root],['资料盘',u.data]].filter(([,item])=>item?.total);
  mount($('#usage'),h(React.Fragment,null,
    ...meters.map(([label,item])=>{
      const pct=Math.round(item.used/item.total*100);
      return h(antd.Card,{size:'small',key:label},h(Statistic,{title:label,value:gb(item.used),
        suffix:'/ '+gb(item.total)}),h(Progress,{percent:pct,status:pct>=85?'exception':'normal'}));
    }),
    h(antd.Card,{size:'small'},h(Statistic,{title:'每日备份',value:backup.ok?'正常':backup.ok===false?'备份异常':'暂无备份'}),
      backup.time&&h('small',null,'最近一次：'+when(Date.parse(backup.time)/1000)+' · '+backup.count+' 份'))),true);
  renderGuard(s.guard);
  renderSplit(s);
  renderShares(s);
  renderDir(s);
  mount($('#share-access'),h(ResourceAccess,{s,field:'shares'}),true);
  mount($('#dir-access'),h(ResourceAccess,{s,field:'directory'}),true);

  renderPeople(s);
}
function RebindDevices(){
  const scopeText=row=>row.protocol===2?'当前及以后新增的合资格广大大共享/专用账号':'仅限广大大 19 号';
  const [rows,setRows]=React.useState([]);
  const [enabled,setEnabled]=React.useState(null);
  const [busy,setBusy]=React.useState(false);
  const [error,setError]=React.useState('');
  async function request(action,device){
    const response=await fetch('/admin/api/rebind-devices',{method:'POST',signal,
      headers:{'Content-Type':'application/json','X-CSRF':CSRF},
      body:JSON.stringify(device?{action,device:device.device,grant:device.grant,
        ...(device.protocol===2?{protocol:device.protocol,account_scope:device.account_scope}:{})}:{action})});
    const result=await response.json();
    if(!response.ok||!result.ok)throw Error('操作未确认，请刷新并核对设备状态。');
    return result;
  }
  async function update(action='list',device){
    if(busy||signal.aborted)return;
    setBusy(true);setError('');
    try{
      if(device){
        const approve=action==='approve';
        const maintenance=action==='enable_maintenance'||action==='disable_maintenance';
        const enable=action==='enable_maintenance';
        if(maintenance){
          const text=enable?'授权这台设备周期维护？\n空闲且满足维护条件时，可在登录失效前重新绑定。请核对范围和完整指纹。':
            '撤回这台设备的周期维护权限？\n失效恢复继续可用，已经发出的操作可能仍在处理。';
          if(!await HubComponents.confirm(text+'\n'+scopeText(device)+'\n'+device.device,!enable)||signal.aborted)return;
          await request(action,device);
          say(enable?'已授权周期维护，设备下次续期时可识别':'已撤回周期维护，失效恢复保持不变');
        }else{
          const message=(approve?'批准这台设备自动重绑？':device.status==='pending'?'拒绝这台设备的申请？':'撤销这台设备的授权？')+
            '\n'+scopeText(device)+'\n'+(approve?'请核对完整指纹。仅恢复失效登录，可自动续期。官网验证码仍需人工处理。':
            '此密钥不能再次申请或续期。再次使用需换新密钥并重新批准。');
          if(!await HubComponents.confirm(message+'\n'+device.device,!approve)||signal.aborted)return;
          await request(action,device);
          say(approve?'已批准这台设备':device.status==='pending'?'已拒绝设备申请':'已撤销设备授权');
        }
      }
      const list=await request('list');
      setEnabled(list.enabled);
      setRows(list.devices);
    }catch(e){
      if(!signal.aborted){setRows([]);setError('未取得最新授权状态，请刷新核对。');}
    }finally{setBusy(false);}
  }
  React.useEffect(()=>{update();},[]);
  const approved=rows.some(row=>row.status==='approved');
  return h(antd.Card,{size:'small',title:'账号池自动重绑',extra:
    h(Button,{size:'small',disabled:busy,onClick:()=>update()},'刷新设备')},
    h('p',{className:'hint'},'批准设备只开启失效恢复。周期维护需另行授权，并由账号池开启。请核对账号范围和本机完整指纹，最多授权一台。'),
    enabled===false&&h('p',null,'自动重绑已停用。仍可撤销，重新启用后未撤销的授权将继续生效。'),
    error?h('p',{role:'alert'},error):!rows.length?h('p',null,busy?'正在查询…':'暂无设备申请或授权'):null,
    ...rows.map(row=>h('div',{key:row.grant,className:'row',style:{flexWrap:'wrap',gap:'8px'}},
      h('div',{style:{flex:'1 1 260px',minWidth:0}},
        h('div',{style:{whiteSpace:'normal'}},scopeText(row)),
        h('strong',null,row.status==='pending'?'待批准 · '+new Date(row.expires*1000).toLocaleTimeString()+' 前有效':enabled?'已授权 · 可自动续期':'已授权 · 已暂停'),
        row.status==='approved'&&row.protocol===2&&h('div',null,row.maintenance_enabled?'周期维护已授权':'周期维护未授权'),
        h('div',{style:{overflowWrap:'anywhere',fontFamily:'monospace',whiteSpace:'normal'}},row.device)),
      h(antd.Space,{wrap:true},
        row.status==='pending'&&h(Button,{type:'primary',disabled:busy||approved||!enabled,onClick:()=>update('approve',row)},'批准设备'),
        row.status==='approved'&&row.protocol===2&&h(Button,{
          disabled:busy||(!enabled&&!row.maintenance_enabled),danger:row.maintenance_enabled,
          onClick:()=>update(row.maintenance_enabled?'disable_maintenance':'enable_maintenance',row)},
          row.maintenance_enabled?'撤回周期维护':'授权周期维护'),
        h(Button,{danger:true,disabled:busy,onClick:()=>update('revoke',row)},row.status==='pending'?'拒绝申请':'撤销授权')))));
}
function renderPeople(s){
  let devices=$('#rebind-devices');
  if(s.can_manage_rebind&&!devices){
    devices=document.createElement('div');
    devices.id='rebind-devices';
    $('#adda').after(devices);
    mount(devices,h(RebindDevices),true);
  }
  if(devices)devices.hidden=!s.can_manage_rebind;
  const owner=s.admins.find(row=>row.permanent)?.email;
  const protectedPerson=row=>row.email===owner&&!s.can_manage_super_admins;
  const actions = { key:'actions', title:'操作', render:(_,row)=>{
    if(row.permanent)return '—';
    if(row.super_admin&&!s.can_manage_super_admins)return '仅站负责人可变更';
    return h(antd.Space,{size:8,wrap:true},
      s.can_manage_super_admins&&!row.me&&h(Button,{size:'small',danger:row.super_admin,
        'data-act':'set_super_admin','data-on':String(!row.super_admin)},row.super_admin?'撤销超级管理员':'设为超级管理员'),
      !row.super_admin&&h(Button,{danger:true,size:'small','data-act':'remove_admin'},'取消管理员'));
  }};
  mount($('#admins'),h(Table,{dataSource:s.admins||[],...HubComponents.recordTable([
    {title:'人员',dataIndex:'email'},
    {title:'身份',render:(_,row)=>row.permanent?'站负责人':row.super_admin?'超级管理员':'普通管理员'},
    {title:'状态',render:(_,row)=>h(antd.Tag,{color:'success'},row.me?'当前账号':'正常')},actions,
  ]),rowKey:'email',pagination:false,size:'small',onRow:item=>({className:'person-table-row','data-email':item.email})}),true);
  mount($('#people'),h(Table,{dataSource:s.people,...HubComponents.recordTable([
    {title:'人员',render:(_,row)=>h('div',null,h('b',null,row.name),h('small',{className:'table-sub'},row.email),
      row.has_key&&!protectedPerson(row)&&h(Button,{type:'link',size:'small','data-act':'new_key'},'换一把钥匙'),
      h('div',{className:'keybox',hidden:true}))},
    {title:'可以发布',render:(_,row)=>protectedPerson(row)?(row.can_publish?'已开通':'未开通'):h(PersonSwitch,{item:row,operation:'toggle'})},
    {title:'超级开发者',render:(_,row)=>protectedPerson(row)?(row.super?'是':'否'):h(PersonSwitch,{item:row,operation:'set_super'})},
    {title:'应用数',dataIndex:'apps'},
  ]),rowKey:'email',pagination:false,size:'small',onRow:item=>({className:'person-table-row','data-email':item.email})}),true);
}
function PersonSwitch({item,operation}){
  const [busy,setBusy]=React.useState(false);
  const [value,setValue]=React.useState(operation==='toggle'?item.can_publish:item.super);
  React.useEffect(()=>setValue(operation==='toggle'?item.can_publish:item.super),[item,operation]);
  const label=operation==='toggle'?'可以发布':'超级开发者';
  return h(antd.Switch,{checked:value,loading:busy,'aria-label':(item.name||item.email)+' · '+label,'data-person-switch':operation,
    onChange:async(next,event)=>{
      const row=event.currentTarget.closest('[data-email]');
      setBusy(true);
      try{
        const result=await act({act:operation,email:item.email,on:next});
        if(!result)return;
        setValue(next);
        if(result.key)showKey(row,result.key);
        else say(result.message||'已保存');
      }finally{setBusy(false);}
    }});
}

function showKey(person,key){
  const box=person.querySelector('.keybox');box.hidden=false;
  const msg=`你的发布钥匙：${key}
照着这个页面做就行（要在公司网络里打开）：https://mkt.bolegames.com/hub/guide`;
  box.innerHTML=`<p>钥匙<b>只显示一次</b>，请仅通过私聊交给该开发者。</p><code style="white-space:pre-wrap">${esc(msg)}</code> <button class="btn quiet" data-act="copy">复制发布信息</button>`;
  box.querySelector('[data-act=copy]').onclick=()=>navigator.clipboard.writeText(msg).then(()=>say('已复制，请仅发送给该开发者'));
}
// ---- Share 素材库：登记/启停/删除库，批准/拒绝/撤回应用的申请
const SHARE_TAG={active:'ok',approved:'idle',applying:'idle',pending:'idle',revoking:'idle',rejected:'bad',failed:'bad',disabled:'bad',missing:'bad'};
const grantedStates=new Set(['active','approved','applying','failed']);
// 停用只代表库不可用。只有保留了授权的项目才允许撤回。
const hasGrant=item=>item.state==='disabled'?item.granted===true:grantedStates.has(item.state);
function ResourcePicker({project,share,close}){
  const {app,backend,items,catalog}=project;
  const [selected,setSelected]=React.useState([]);
  const [q,setQuery]=React.useState('');
  const [busy,setBusy]=React.useState(false);
  const [error,setError]=React.useState('');
  const sending=React.useRef(false);
  const label=share?'素材库':'通讯录名单';
  const options=catalog.map(lib=>{
    const record=items.get(lib.id)?.[0]?.item;
    const granted=record&&hasGrant(record);
    const unavailable=share&&!lib.enabled;
    const locked=granted||unavailable||record?.state==='revoking';
    const status=unavailable?'已停用':granted?'已开通':record?.state==='revoking'?'撤回中':
      record?.state==='pending'?'待审批':record?.state==='rejected'?'已拒绝':'';
    return {...lib,locked,granted,status,reason:record?.request_reason};
  });
  const visible=options.filter(i=>(i.name+' '+i.id).toLowerCase().includes(q.trim().toLowerCase()));
  async function submit(){
    if(!selected.length||sending.current||signal.aborted)return;
    sending.current=true;setBusy(true);setError('');
    try{
      const result=await act({act:share?'share_open':'directory_open',id:backend.id,
        expected_revision:backend.access_revisions[share?'shares':'directory'],
        project:app.owner_email.toLowerCase()+'|'+app.slug,resources:selected});
      if(!result){setError('未能开通。请核对所选范围或刷新页面。');return;}
      close();
      say(result.message,true);
      await load();
    }catch{say('连接中断，请刷新后核对开通范围。',true);}
    finally{sending.current=false;setBusy(false);}
  }
  return h(antd.Modal,{open:true,centered:true,width:520,rootClassName:'resource-picker',title:'开通'+label+'权限',
    maskClosable:false,closable:!busy,keyboard:!busy,confirmLoading:busy,
    okText:selected.length?'确认开通（'+selected.length+'）':'确认开通',okButtonProps:{disabled:!selected.length},
    cancelText:'取消',cancelButtonProps:{disabled:busy},onOk:submit,onCancel:()=>{if(!sending.current)close();}},
    h('div',{className:'scope-summary'},h('strong',null,app.name),' · '+(app.owner_name||app.owner_email)+' / '+app.slug),
    h('p',null,'勾选要新增的'+label+'，可多选。内测和正式版共用只读权限，开通后应用后台会重启。'),
    h(antd.Input,{allowClear:true,placeholder:'搜索名称或编号','aria-label':'搜索'+label,value:q,onChange:e=>setQuery(e.target.value)}),
    h('div',{className:'scope-count'},h('span',{role:'status'},'共 '+visible.length+' 项 · 已选 '+selected.length+' 项'),
      h(Button,{size:'small',type:'link',disabled:!selected.length||busy,onClick:()=>setSelected([])},'清空选择')),
    h('div',{className:'scope-list',role:'group','aria-label':'开通范围'},
      visible.length?visible.map(i=>h(antd.Checkbox,{key:i.id,'data-scope':i.id,
        checked:!!i.granted||selected.includes(i.id),disabled:!!i.locked||busy,
        onChange:e=>{const on=e.target.checked;setSelected(prev=>on?[...prev,i.id]:prev.filter(id=>id!==i.id));}},
        h('span',null,i.name),i.status&&h(antd.Tag,{bordered:false},i.status),
        h('small',null,i.id+(i.reason?' · '+i.reason:'')))):
        h(Empty,{image:Empty.PRESENTED_IMAGE_SIMPLE,description:options.length?'没有匹配结果':'暂无'+label})),
    error&&h(antd.Alert,{type:'error',message:error}));
}
// 申请页保留版本生效明细。管理页按作者、项目和资料合并，只给一个操作入口。
function ResourceAccess({s,field}){
  const share=field==='shares', label=share?'素材库':'名单', prefix=share?'share':'directory';
  const [search,setSearch]=React.useState('');
  const [filter,setFilter]=React.useState('all');
  const [picker,setPicker]=React.useState(null);
  const opener=React.useRef(null);
  function closePicker(){
    setPicker(null);
    requestAnimationFrame(()=>{if(!signal.aborted&&opener.current?.isConnected)opener.current.focus({preventScroll:true});});
  }
  const catalog=(share?s.share_libs:s.dirlists)||[];
  const projects=new Map(), projectKey=app=>JSON.stringify([(app.owner_email||'').toLowerCase(),app.slug]);
  for(const app of s.apps){
    if(app.status==='removed'||app.type==='download')continue;
    const key=projectKey(app);
    if(!projects.has(key))projects.set(key,{app,items:new Map()});
    const project=projects.get(key);
    if(app.stage==='live')project.app=app;
    if(['python','node'].includes(app.type)&&(!project.backend||app.stage==='live'))project.backend=app;
    for(const item of app[field]||[]){
      if(!project.items.has(item.id))project.items.set(item.id,[]);
      project.items.get(item.id).push({app,item});
    }
  }
  if(share)for(const orphan of s.share_orphans||[]){
    const app=s.apps.find(a=>a.id===orphan.id);
    if(!app)continue;
    const project=projects.get(projectKey(app));
    if(project&&!project.items.has(orphan.share))project.items.set(orphan.share,[{app,item:{id:orphan.share,name:orphan.share_name,state:'approved',text:'已不再申请，但批准还在'}}]);
  }
  const rows=[];
  for(const [key,project] of projects){
    const {app,items,backend}=project;
    const scopes=[];
    for(const [rid,versions] of items){
      const {app:target,item}=versions.find(v=>v.item.state==='failed')||versions[0];
      const detail=versions.every(v=>v.item.text===item.text)?item.text:
        versions.map(v=>(v.app.stage==='lab'?'内测':'正式')+' · '+v.item.text).join(' / ');
      scopes.push({rid,id:target.id,item,detail});
    }
    rows.push({key,app,backend,items,catalog,scopes});
  }
  const matches=item=>filter==='approved'?hasGrant(item):filter===item.state;
  const shown=rows.filter(r=>(filter==='all'||(r.scopes.length?r.scopes.some(o=>matches(o.item)):filter==='off'))&&
    [r.app.name,r.app.owner_name,r.app.owner_email,r.app.slug,...r.scopes.flatMap(o=>[o.item.name,o.rid])]
      .join(' ').toLowerCase().includes(search.trim().toLowerCase()));
  const columns=[
    {title:'应用',render:(_,r)=>h('div',null,h('strong',null,r.app.name),
      h('small',{className:'table-sub'},(r.app.owner_name||r.app.owner_email)+' · '+r.app.slug))},
    {title:label+'权限',render:(_,r)=>!r.scopes.length?'未开通':h('div',null,r.scopes.map(({rid,id,item,detail})=>
      h('div',{className:'scope-item',key:rid,'data-id':id,'data-revision':r.app.access_revisions[field],
        'data-resource':item.name,'data-app':r.app.name,[share?'data-share':'data-list']:rid},
        h('div',null,item.name,h('small',{className:'table-sub'},rid),
          detail&&![HubProjects.labels[item.state],'已生效','等管理员批准'].includes(detail)&&h('small',{className:'table-sub'},detail)),
        h(antd.Tag,{bordered:false,color:({ok:'success',bad:'error'})[SHARE_TAG[item.state]]},HubProjects.labels[item.state]||item.text),
        hasGrant(item)&&h(Button,{size:'small',danger:true,'data-act':prefix+'_revoke','aria-label':'撤回'+item.name+'权限'},'撤回'))))},
    {title:'操作',render:(_,r)=>!r.backend?'待补后台':
      h(Button,{size:'small','data-open-scope':prefix,'aria-haspopup':'dialog',onClick:e=>{opener.current=e.currentTarget;setPicker(r);}},'开通')},
  ];
  return h('div',{className:'resource-access'},
    picker&&h(ResourcePicker,{project:picker,share,close:closePicker}),
    h('div',{className:'resource-filters'},
      h(antd.Input,{allowClear:true,placeholder:'搜索应用、作者或'+label,'aria-label':'搜索应用、作者或'+label,value:search,onChange:e=>setSearch(e.target.value)}),
      h(antd.Select,{value:filter,'aria-label':'筛选授权状态',onChange:setFilter,options:[
        ['all','全部状态'],['approved','已授权'],['pending','待审批'],['waiting_backend','待补后台'],['rejected','已拒绝'],['off','未申请']
      ].map(([value,label])=>({value,label}))})),
    h(Table,{...HubComponents.recordTable(columns),dataSource:shown,size:'small',tableLayout:'fixed',pagination:shown.length>20?{pageSize:20,showSizeChanger:false}:false,
      onRow:r=>({'data-project-id':r.app.id}),
      locale:{emptyText:h(Empty,{image:Empty.PRESENTED_IMAGE_SIMPLE,description:rows.length?'没有匹配的应用':'暂无应用'})}}));
}
function requestRows(s,field){
  return s.apps.filter(a=>a.status!=='removed'&&a[field]?.some(x=>!x.direct))
    .map(a=>({...a,[field]:a[field].filter(x=>!x.direct)}))
    .sort((a,b)=>((a.owner_email||'')+a.slug).localeCompare((b.owner_email||'')+b.slug)||(a.stage==='live'?0:1)-(b.stage==='live'?0:1));
}
function confirmRevoke(row,label){
  const title=row.dataset.resource?'撤回「'+row.dataset.app+'」对「'+row.dataset.resource+'」的权限？':'撤回'+label+'权限？';
  return HubComponents.confirm(title+'\n内测和正式版会同时失去这项权限，相关后台会重启。其他授权保持不变。',true);
}
function renderShares(s){
  const libs=s.share_libs||[];
  const enabled=new Set(libs.filter(lib=>lib.enabled).map(lib=>lib.id));
  $('#share-count').textContent=libs.length?libs.length+' 个':'';
  renderResourceRows($('#shares'),libs.length?libs.map(l=>{
    const m=l.mount||{};
    const tag=l.mounting?'<span class="tag idle">挂载中</span>':!l.enabled?'<span class="tag idle">已停用</span>':m.ok?'<span class="tag ok">已挂载</span>':'<span class="tag bad">挂载失败</span>';
    return `<div class="person" data-share="${esc(l.id)}"><div><h3 style="margin:0;font-size:16px">${esc(l.name)} <small class="num">${esc(l.id)}</small> ${tag}</h3>
      <div class="meta"><span class="num">${esc(l.server)}:${esc(l.export)}</span>${m.msg&&!m.ok?`<span>${esc(String(m.msg).slice(0,200))}</span>`:''}${m.at?`<span>${when(m.at)} 检查</span>`:''}
      <span>${l.users.length?'在用：'+l.users.map(esc).join('、'):'没有应用在用'}</span></div></div>
      <div class="actions">${l.mounting?'':l.enabled?`<button class="btn quiet" data-act="share_lib_enable" title="重新挂一次">重新挂载</button><button class="btn stop" data-act="share_lib_disable">停用</button>`
        :`<button class="btn" data-act="share_lib_enable">启用</button><button class="btn stop" data-act="share_lib_del">删除</button>`}</div></div>`}).join('')
    :'<div class="empty"><strong>还没有登记素材库</strong>先请 IT 把要用的 Share 文件夹只读开放给服务器，再在下面登记。</div>','素材库',true);
  // 授权共用，实际生效情况按实例分别展示。
  const rows=requestRows(s,'shares');
  const orphans=(s.share_orphans||[]).filter(o=>!s.apps.some(a=>a.id===o.id&&a.shares?.some(x=>x.id===o.share)));
  renderResourceRows($('#share-reqs'),rows.length||orphans.length?rows.map(a=>`<div class="row" id="shares-requests-${esc(a.id)}" data-id="${esc(a.id)}" data-revision="${esc(a.access_revisions.shares)}"><div><h3>${esc(a.name)} <small>${a.stage==='lab'?'内测':'正式'}</small></h3>
     <div class="meta"><span>${esc(a.owner_name)}</span>${a.share_msg?`<span>${esc(a.share_msg.slice(0,200))}</span>`:''}</div>
     ${a.shares.map(x=>`<div class="meta" data-share="${esc(x.id)}"><b>${esc(x.name)}</b><span class="tag ${SHARE_TAG[x.state]||'idle'}">${esc(x.text)}</span>${['waiting_backend','pending'].includes(x.state)&&x.request_reason?'<span>申请理由 · '+esc(x.request_reason)+'</span>':''}
       ${enabled.has(x.id)&&['python','node'].includes(a.type)&&['pending','rejected'].includes(x.state)?'<button class="link" data-act="share_grant">批准</button>':''}
       ${['python','node'].includes(a.type)&&['pending','active','approved','applying','failed'].includes(x.state)?'<button class="link" data-act="share_deny">拒绝</button>':''}
       ${hasGrant(x)?'<button class="link" data-act="share_revoke">撤回</button>':''}</div>`).join('')}
     </div></div>`).join('')
    +orphans.map(o=>`<div class="row" data-id="${esc(o.id)}" data-revision="${esc(s.apps.find(a=>a.id===o.id)?.access_revisions.shares)}"><div><h3>${esc(o.name)}</h3>
     <div class="meta" data-share="${esc(o.share)}"><b>${esc(o.share_name)}</b><span class="tag idle">已不再申请，但批准还在</span>
       <button class="link" data-act="share_revoke">撤回</button></div></div></div>`).join('')
    :'<div class="empty"><strong>没有应用申请素材库</strong>作者可在「我的发布」申请素材库，也可随发布包提交申请。</div>','应用与申请',false);
}
listen('click',async e=>{
  const b=e.target.closest('#shares [data-act], #share-reqs [data-act], #share-access [data-act]');if(!b)return;e.stopImmediatePropagation();
  const a=b.dataset.act,share=b.closest('[data-share]').dataset.share,row=b.closest('[data-id]');
  const body={act:a,share};if(row){body.id=row.dataset.id;body.expected_revision=row.dataset.revision;}
  if(a==='share_deny'){const r=await HubComponents.prompt('拒绝原因（开发者可见）');if(r===null)return;if(!r.trim()){say('请填写拒绝原因');return}body.reason=r.trim()}
  if(a==='share_revoke'&&!await confirmRevoke(row,'素材库'))return;
  if(a==='share_lib_disable'&&!await HubComponents.confirm('停用素材库？\n所有使用该库的应用都会重启并失去访问权限，随后卸载素材库。',true))return;
  if(a==='share_lib_del'&&!await HubComponents.confirm('删除素材库登记？\n所有应用对该库的授权将一并清除。',true))return;
  await saveResource(b,body);
},true);
async function saveResource(button,body){
  if(signal.aborted||!button.isConnected||button.disabled)return;
  button.disabled=true;
  try{
    const result=await act(body);
    if(result)say(result.message,true);
    await load();
  }catch{say('网络中断，请刷新后核对权限状态。',true);}
  finally{button.disabled=false;}
}
$('#share-add').addEventListener('submit',async e=>{
  e.preventDefault();
  const f=e.target.elements, source=f['source'].value.trim(), split=source.indexOf(':');
  if(split<1 || !source.slice(split+1).startsWith('/')){say('共享地址请填成 IP:/共享路径',false);return}
  const btn=e.target.querySelector('button');btn.disabled=true;
  try{const j=await act({act:'share_lib_add',share:f['share'].value.trim(),name:f['name'].value.trim(),server:source.slice(0,split),export:source.slice(split+1),it_confirmed:f['it_confirmed'].checked});
    if(j){e.target.reset();say(j.message,true);load()}}finally{btn.disabled=false}
});
// ---- 通讯录名单：定义名单（部门编号），批准/拒绝/撤回应用的申请
function renderDir(s){
  const lists=s.dirlists||[],r=s.directory_refresh||{};
  $('#dir-count').textContent=lists.length?lists.length+' 个':'';
  $('#dir-refresh').innerHTML=(r.updated_at?'通讯录最近更新：'+when(Date.parse(r.updated_at)/1000)+(r.count?' · 全公司 '+r.count+' 人':''):'等待首次同步，通常在启动后 30 秒内完成。')
    +(r.warning?` <span class="tag bad">${esc(String(r.warning).slice(0,200))}</span>`:'');
  const users={};
  for(const a of s.apps||[])for(const x of a.directory||[])if(x.approved&&a.status!=='removed')(users[x.id]=users[x.id]||new Set()).add(a.name);
  renderResourceRows($('#dirlists'),lists.length?lists.map(l=>`<div class="person" data-list="${esc(l.id)}"><div><h3 style="margin:0;font-size:16px">${esc(l.name)} <small class="num">${esc(l.id)}</small> <span class="tag ${l.count?'ok':'idle'}">${l.count==null?'人数待统计':l.count+' 人'}</span></h3>
      <div class="meta"><span class="num">部门编号：${(l.depts||[]).map(esc).join('、')}</span>
      <span>${users[l.id]?'在用：'+[...users[l.id]].map(esc).join('、'):'没有应用在用'}</span></div></div>
      <div class="actions"><button class="btn quiet" data-act="dirlist_edit">修改</button><button class="btn stop" data-act="dirlist_del">删除</button></div></div>`).join('')
    :'<div class="empty"><strong>还没有名单</strong>在下面填编号、名称和钉钉部门编号。</div>','通讯录名单',true);
  const rows=requestRows(s,'directory');
  renderResourceRows($('#dir-reqs'),rows.length?rows.map(a=>`<div class="row" id="directory-requests-${esc(a.id)}" data-id="${esc(a.id)}" data-revision="${esc(a.access_revisions.directory)}"><div><h3>${esc(a.name)} <small>${a.stage==='lab'?'内测':'正式'}</small></h3>
     <div class="meta"><span>${esc(a.owner_name||'')}</span></div>
     ${a.directory.map(x=>`<div class="meta" data-list="${esc(x.id)}"><b>${esc(x.name)}</b><span class="tag ${SHARE_TAG[x.state]||'idle'}">${esc(x.text)}</span>${['waiting_backend','pending'].includes(x.state)&&x.request_reason?'<span>申请理由 · '+esc(x.request_reason)+'</span>':''}
       ${['python','node'].includes(a.type)&&['pending','rejected'].includes(x.state)?'<button class="link" data-act="directory_grant">批准</button>':''}
       ${['python','node'].includes(a.type)&&['pending','active','approved','applying','failed'].includes(x.state)?'<button class="link" data-act="directory_deny">拒绝</button>':''}
       ${['active','approved','applying','failed'].includes(x.state)?'<button class="link" data-act="directory_revoke">撤回</button>':''}</div>`).join('')}
     </div></div>`).join('')
    :'<div class="empty"><strong>没有应用申请名单</strong>作者可在「我的发布」申请通讯录名单，也可随发布包提交申请。</div>','应用与申请',false);
}
const parseDepts=v=>String(v).split(/[,，\s]+/).filter(Boolean).map(Number);
listen('click',async e=>{
  const b=e.target.closest('#dirlists [data-act], #dir-reqs [data-act], #dir-access [data-act]');if(!b)return;e.stopImmediatePropagation();
  const a=b.dataset.act,list=b.closest('[data-list]').dataset.list,row=b.closest('[data-id]');
  const body={act:a,list};if(row){body.id=row.dataset.id;body.expected_revision=row.dataset.revision;}
  if(a==='dirlist_edit'){
    const l=(lastState.dirlists||[]).find(x=>x.id===list)||{};
    const name=await HubComponents.prompt('名单名称',l.name||'');if(name===null)return;
    const d=await HubComponents.prompt('钉钉部门编号（多个用逗号隔开，含下级部门）',(l.depts||[]).join(','));if(d===null)return;
    const depts=parseDepts(d);if(!name.trim()||!depts.length||depts.some(n=>!Number.isInteger(n)||n<=0)){say('名称不能空，部门编号要是正整数');return}
    body.name=name.trim();body.depts=depts;
  }
  if(a==='dirlist_del'&&!await HubComponents.confirm('删除名单？\n所有相关授权将被收回，使用该名单的应用会重启。',true))return;
  if(a==='directory_deny'){const r=await HubComponents.prompt('拒绝原因（开发者可见）');if(r===null)return;if(!r.trim()){say('请填写拒绝原因');return}body.reason=r.trim()}
  if(a==='directory_revoke'&&!await confirmRevoke(row,'名单'))return;
  await saveResource(b,body);
},true);
$('#dirlist-add').addEventListener('submit',async e=>{
  e.preventDefault();const f=e.target.elements,depts=parseDepts(f['depts'].value);
  if(!depts.length||depts.some(n=>!Number.isInteger(n)||n<=0)){say('部门编号要是正整数');return}
  const btn=e.target.querySelector('button');btn.disabled=true;
  try{const j=await act({act:'dirlist_add',list:f['list'].value.trim(),name:f['name'].value.trim(),depts});
    if(j){e.target.reset();say(j.message,true);load()}}finally{btn.disabled=false}
});
function renderSplit(s){
  const box=$('#split'),on=!!s.admin_split,adm=s.admin_origin||'',here=location.origin===adm;
  const link=`<a href="${esc(adm)}/admin/" target="_blank" rel="noopener">${esc(adm.replace(/^https?:\/\//,''))}</a>`;
  let tag,meta,btn='';
  if(on){tag='<span class="tag ok">已开启</span>';meta=`旧管理链接会自动跳转至 ${link}。`;
    btn='<button class="btn stop" data-split="off">关闭</button>'}
  else{tag='<span class="tag idle">未开启</span>';
    meta=here?'当前使用独立管理网址，可在此开启。':`请先打开新网址 ${link}，确认可以访问后在该页面开启。`;
    if(here)btn='<button class="btn go" data-split="on">开启</button>'}
  renderMarkup(box,`<div class="person"><div><h3 style="margin:0;font-size:16px">独立管理网址 ${tag}</h3><div class="meta"><span>${meta}</span></div></div><div class="actions">${btn}</div></div>`);
}
listen('click',async e=>{
  const b=e.target.closest('#split [data-split]');if(!b)return;e.stopImmediatePropagation();
  const on=b.dataset.split==='on';
  if(!await HubComponents.confirm(on?'开启独立管理网址？\n管理页、我的发布和操作记录会自动跳转至新网址。':'关闭独立管理网址？\n新旧网址均可进入管理页，旧网址的管理接口将与同事的应用同站。',!on))return;
  b.disabled=true;
  let j=null;
  try{j=await act({act:'admin_split',on})}catch(err){say('没连上服务器，不确定操作做了没有，已重新读取',true)}
  finally{b.disabled=false}
  if(j)say(on?'已开启独立管理网址':'已关掉独立管理网址，新旧网址都能进',true);
  load();
},true);
function renderGuard(g){
  const box=$('#guard');
  if(!g){mount(box,h(Empty,{image:Empty.PRESENTED_IMAGE_SIMPLE,description:'本机测试，没有门禁信息'}),true);return}
  if(!g.installed){mount(box,h(Empty,{image:Empty.PRESENTED_IMAGE_SIMPLE,description:'服务器上还没装应用门禁'}),true);return}
  const last=g.last||{},t=last.time?when(last.time):'';
  let tag,meta,btn;
  if(g.alarm){tag='<span class="tag bad">没生效</span>';meta=`应用照常在跑，但可能能互相连。${g.reason?'原因：'+esc(g.reason.slice(0,200)):''}${t?' · '+t:''}`;
    btn='<button class="btn go" data-act="guard_on">重试恢复</button><button class="btn stop" data-act="guard_off">撤掉门禁</button>'}
  else if(g.off){tag='<span class="tag idle">已撤掉</span>';meta=`${esc(g.off.by||'管理员')} ${g.off.at?when(g.off.at):''} 撤掉的。现在应用之间能互相连。`;
    btn='<button class="btn go" data-act="guard_on">恢复门禁</button>'}
  else{tag='<span class="tag ok">生效中</span>';meta=`保护着 ${last.accounts??'?'} 个应用${t?' · 最近加载 '+t:''}`;
    btn='<button class="btn stop" data-act="guard_off">撤掉门禁</button>'}
  renderMarkup(box,`<div class="person"><div><h3 style="margin:0;font-size:16px">应用门禁 ${tag}</h3><div class="meta"><span>${meta}</span></div></div><div class="actions">${btn}</div></div>`);
}
listen('click',async e=>{
  const b=e.target.closest('#guard [data-act]');if(!b)return;e.stopImmediatePropagation();
  const on=b.dataset.act==='guard_on';
  if(!await HubComponents.confirm(on?'恢复应用门禁？\n将重新加载门禁规则，应用无需重启。':'撤掉应用门禁？\n应用会继续运行，但可相互连接。发布或重启服务器后门禁仍会关闭，需手动恢复。',!on))return;
  b.disabled=true;const label=b.textContent;b.textContent='处理中…';
  let j=null;
  try{j=await act({act:b.dataset.act,confirm:true})}
  catch(err){say('没连上服务器，不确定操作做了没有，已重新读取门禁状态',true)}
  finally{b.disabled=false;b.textContent=label}
  if(j){say(j.message,true);if(j.guard)renderGuard(j.guard);else load()}else load()
},true);
listen('click',async e=>{
  const b=e.target.closest('[data-act]');if(!b||b.dataset.act==='copy')return;const row=b.closest('[data-id]'),id=row&&row.dataset.id,a=b.dataset.act;
  if(a==='inspect'){const app=[...lastState.apps,...lastState.fixed].find(item=>item.id===id);if(app)projectDrawer(app);return;}
  if(a==='ask'){row.classList.add('asking');row.querySelector('.reason input').focus();return}
  if(a==='cancel'){row.classList.remove('asking');row.querySelector('[data-act=ask]').focus();return}
  if(a==='relay-yes'||a==='relay-no'){const j=await act({act:'relay_confirm',id,value:a==='relay-yes'});if(j){say(j.message);load()}return}
  if(a==='login-expand'){const id=+b.closest('.person').dataset.dept;
    if(expanded.has(id)){expanded.delete(id);renderLogin(login);return}
    expanded.add(id);renderLogin(login);if(await ensureTree())renderLogin(login);return}
  if(a==='kick'){
    if(!b.classList.contains('sure')){b.classList.add('sure');b.textContent='确定禁止登录？';setTimeout(()=>{if(b.isConnected){b.classList.remove('sure');b.textContent='禁止登录'}},4000);return}
    const j=await act({act:'kick',email:b.closest('[data-email]').dataset.email});if(j){renderLogin(j.login);say(j.message,true)}return}
  if(a==='unblock'){const j=await act({act:'unblock',email:b.closest('[data-email]').dataset.email});if(j){renderLogin(j.login);say(j.message)}return}
  if(a==='perm-who'){const id=+b.dataset.dept;if(permOpen.has(id)){permOpen.delete(id);renderPerm(lastState);return}
    permOpen.add(id);renderPerm(lastState);if(await ensureTree())renderPerm(lastState);return}
  if(a==='login-rm'){const p=b.closest('.person');
    const depts=login.depts.map(d=>d.id).filter(i=>String(i)!==p.dataset.dept),users=login.users.map(u=>u.email).filter(x=>x!==p.dataset.user);
    await saveLogin(depts,users,'已移出');return}
  if(a==='perm'){
    window.addEventListener('hashchange',()=>{
      if(location.hash!=='#s-perm')return;
      const kind=b.dataset.permKind==='fixed'?'fixed':'app';
      const heading=$('#perm [data-perm-kind="'+kind+'"][data-perm-app="'+CSS.escape(id)+'"]');
      if(!heading)return;
      heading.focus({preventScroll:true});
      revealPermission(heading);
    },{once:true,signal});
    location.hash='s-perm';
    return;
  }
  if(a==='perm-old'){row.querySelector('.perm').hidden=false;row.querySelector('textarea').focus();return}
  if(a==='perm-cancel'){row.querySelector('.perm').hidden=true;return}
  if(a==='perm-save'){const emails=row.querySelector('textarea').value.split(/[\s,，;；]+/).filter(Boolean);const j=await act({act:'set_allow',id,emails});if(j){say(j.message);load()}return}
  if(a==='metadata-open'){
    const app=[...lastState.apps,...lastState.fixed].find(x=>x.id===id);
    const peers=app.fixed?[app]:lastState.apps.filter(p=>p.slug===app.slug&&p.owner_email===app.owner_email);
    HubProjects.edit({app,peers,admin:true,source:b,signal,async save(data){
      const r=await fetch('/admin/api/action',{method:'POST',signal,
        headers:{'Content-Type':'application/json','X-CSRF':CSRF},body:JSON.stringify({...data,act:'set_metadata'})});
      const result=await r.json();
      if(!result.ok)throw Error(result.message||'未能保存，请刷新后重试。');
      say(result.message);await load();
    }});
    return;
  }
  if(a==='delete'&&!b.classList.contains('sure')){b.classList.add('sure');b.textContent='确定删除？';setTimeout(()=>{if(b.isConnected){b.classList.remove('sure');b.textContent='删除'}},4000);return}
  if(a==='unlist'&&!b.classList.contains('sure')){b.classList.add('sure');b.lastChild.textContent='确定下架？';setTimeout(()=>{if(b.isConnected){b.classList.remove('sure');b.lastChild.textContent='下架'}},4000);return}
  if(a==='set_super_admin'){
    const email=b.closest('[data-email]').dataset.email,on=b.dataset.on==='true';
    const message=on?'设为超级管理员？\n'+email+' 将能查看、导出全员操作记录，查看钉钉通知明细和管理应用通知。对方需要重新登录。':
      '撤销超级管理员权限？\n'+email+' 将恢复为普通管理员。所有已登录设备将立即退出。';
    if(!await HubComponents.confirm(message,true)||signal.aborted||!b.isConnected)return;
    b.disabled=true;
    try{
      const result=await act({act:a,email,on});
      if(result)say(result.message);
      await load();
    }catch{say('身份变更结果未确认，请刷新后查看。')}
    finally{b.disabled=false;}
    return;
  }
  if(a==='remove_admin'){
    if(!b.classList.contains('sure')){b.classList.add('sure');b.textContent='确定取消？';setTimeout(()=>{if(b.isConnected){b.classList.remove('sure');b.textContent='取消管理员'}},4000);return}
    const j=await act({act:'remove_admin',email:b.closest('[data-email]').dataset.email});if(j){say(j.message);load()}return}
  if(a==='new_key'){
    const person=b.closest('#people [data-email]');
    if(!person||b.disabled)return;
    if(!await HubComponents.confirm('更换发布钥匙？\n'+person.dataset.email+' 的旧钥匙将立即失效。请将新钥匙单独交给本人。',true))return;
    if(signal.aborted||!person.isConnected)return;
    const uncertain='请再换一把，以最后一次成功显示的钥匙为准';
    const box=person.querySelector('.keybox');
    box.hidden=true;
    box.replaceChildren();
    b.disabled=true;
    try{
      const j=await act({act:'new_key',email:person.dataset.email},uncertain);
      if(j?.key){showKey(person,j.key);say('旧钥匙已作废')}
      else if(j)say(uncertain);
    }catch{say(uncertain)}
    finally{b.disabled=false;}
    return;
  }
  const body={act:a,id};
  const app=lastState?.apps.find(x=>x.id===id);
  if(a==='approve'&&app?.live_status==='unlisted'){if(!await HubComponents.confirm('确定更新并重新上架吗？会恢复到原正式网址，保留原数据。'))return;body.relist_confirm=true;}
  if(a==='reject'){body.reason=row.querySelector('.reason input').value.trim();if(!body.reason){say('请填写退回原因，说明需要修改的内容。');row.querySelector('.reason input').focus();return}}
  b.disabled=true;const label=b.lastChild.textContent;b.lastChild.textContent=a==='approve'?'上架中…':'处理中…';
  const j=await act(body);b.disabled=false;b.lastChild.textContent=label;
  if(j){say(j.message);load()}
});
// 按部门设权限：下拉里列出全公司部门（第一次点开时读通讯录）
let chosenDept,deptOptions=[];
async function fillDepts(open){
  if(!open||deptOptions.length||!(await ensureTree()))return;
  const ids=Object.keys(T.byId).map(Number).filter(id=>id!==1).sort((a,b)=>path(a).localeCompare(path(b),'zh'));
  deptOptions=ids.map(value=>({value,label:path(value)+'（'+(T.total[value]||0)+' 人）'}));
  departmentPicker();
}
function departmentPicker(){
  mount($('#dept-select'),h(antd.Select,{options:deptOptions,value:chosenDept,showSearch:{optionFilterProp:'label'},
    placeholder:'选择或搜索部门','aria-label':'选一个部门',onOpenChange:fillDepts,
    onChange:value=>{chosenDept=value;departmentPicker();}}));
}
departmentPicker();
$('#addd').addEventListener('submit',e=>{
  e.preventDefault();if(!chosenDept)return;
  if(!extraDepts.some(item=>item.id===chosenDept))extraDepts.push({id:chosenDept,name:path(chosenDept)});
  chosenDept=undefined;departmentPicker();renderPerm(lastState);say('部门已添加，选择权限后自动保存');
});
$('#addu').addEventListener('submit',e=>{e.preventDefault();const v=e.target.email.value.trim().toLowerCase();
  if(v&&!extraUsers.includes(v))extraUsers.push(v);e.target.reset();renderPerm(lastState);say('人员已添加，选择权限后自动保存')});
$('#adda').addEventListener('submit',async e=>{
  e.preventDefault();const f=new FormData(e.target);
  const j=await act({act:'add_admin',email:f.get('email')});
  if(j){e.target.reset();say(j.message);load()}
});
$('#addp').addEventListener('submit',async e=>{
  e.preventDefault();const f=new FormData(e.target);
  const j=await act({act:'add_person',name:f.get('name'),email:f.get('email')});
  if(j){e.target.reset();say('开发者已添加。开启「可以发布」后生成发布钥匙。');load()}
});
HubTheme.holdFirstPaint(load());
});
