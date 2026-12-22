HubNavigation.register('notices', ({ query, signal }) => {
  const { createElement:h, useEffect, useRef, useState } = React;
  const { Alert, Button, Card, Descriptions, Empty, Form, Input, Modal, Select, Space, Table, Tabs, Tag } = antd;
  const root=query('#notices-root');
  const endpoint='/admin/api/notices';
  const states={on:'已开通',paused:'已暂停',off:'未开通'};
  const colors={'钉钉已接收':'success','已开通':'success','已暂停':'warning','已拦截':'warning','失败':'error','结果未知':'warning'};
  const defaults={source:'',recipient:'',days:'90',result:''};
  const currentTab=()=>({ '#access':'access', '#requests':'requests' })[location.hash]||'records';
  const formatter=new Intl.DateTimeFormat('zh-CN',{year:'numeric',month:'2-digit',day:'2-digit',hour:'2-digit',minute:'2-digit',hour12:false});
  const stamp=at=>formatter.format(new Date(at*1000));
  const badge=text=>h(Tag,{bordered:false,color:colors[text]},text);
  const options=(values,names)=>values.map((value,index)=>({value,label:names[index]}));
  async function api(url,options){
    const response=await fetch(url,{signal,...options});
    if(response.status===401||response.status===403){
      if(!options?.method || response.status===401) location.reload();
      throw Error('当前登录身份无权操作，请重新登录。');
    }
    const data=await response.json().catch(()=>({}));
    if(!response.ok)throw Error(data.message||'暂时无法连接中枢，请重试。');
    return data;
  }
  function App(){
    const [tab,setTab]=useState(currentTab);
    const [filter,setFilter]=useState(defaults);
    const [criteria,setCriteria]=useState(defaults);
    const [page,setPage]=useState({rows:[],next:null,sources:{},results:[]});
    const [access,setAccess]=useState({apps:[],changes:[]});
    const [recordState,setRecordState]=useState({busy:false,error:''});
    const [accessState,setAccessState]=useState({busy:false,error:'',message:''});
    const [dialog,setDialog]=useState(null);
    const [dialogBusy,setDialogBusy]=useState(false);
    const current=useRef(0), permissionRequest=useRef(0), filterTimer=useRef(0);
    const names={...page.sources,...Object.fromEntries(access.apps.map(app=>[app.source,app.name]))};

    useEffect(()=>{
      const route=()=>setTab(currentTab());
      window.addEventListener('hashchange',route);
      return()=>{window.removeEventListener('hashchange',route);clearTimeout(filterTimer.current);};
    },[]);
    useEffect(()=>{
      HubTheme.holdFirstPaint(tab==='records'?loadRecords(false,criteria):loadAccess());
      return()=>{current.current++;permissionRequest.current++;};
    },[tab,criteria]);

    function change(name,value){
      const next={...filter,[name]:value||''};
      setFilter(next);
      clearTimeout(filterTimer.current);
      if(name==='recipient')filterTimer.current=setTimeout(()=>setCriteria(next),250);
      else setCriteria(next);
    }
    function clear(){
      clearTimeout(filterTimer.current);
      setFilter(defaults);setCriteria({...defaults});
    }
    async function loadRecords(append,query=criteria){
      const sequence=++current.current;
      setRecordState({busy:true,error:''});
      const params=new URLSearchParams(Object.entries(query).filter(([,value])=>value));
      if(query.days==='1')params.set('midnight',Math.floor(new Date().setHours(0,0,0,0)/1000));
      if(append&&page.next)params.set('before',page.next);
      try{
        const data=await api(endpoint+'?'+params);
        if(current.current!==sequence)return;
        setPage(old=>({rows:append?[...old.rows,...data.rows]:data.rows, next:data.next, sources:data.sources, results:data.results}));
        setRecordState({busy:false,error:''});
      }catch(error){if(current.current===sequence)setRecordState({busy:false,error:error.message});}
    }
    async function loadAccess(keepMessage=false){
      const sequence=++permissionRequest.current;
      setAccessState(old=>({busy:true,error:'',message:keepMessage?old.message:''}));
      try{
        const data=await api(endpoint+'?view=access');
        if(sequence!==permissionRequest.current)return false;
        setAccess(data);setAccessState(old=>({...old,busy:false}));return true;
      }catch(error){
        if(sequence===permissionRequest.current)setAccessState({busy:false,error:error.message,message:''});
        return false;
      }
    }
    function showDetail(row){
      setDialog({title:'发送详情',items:[
        ['时间',stamp(row.at)],['来源',names[row.source]||row.source],
        ['收件人',[row.name,row.work_id,row.recipient].filter(Boolean).join(' · ')||'无法识别'],
        ['脱敏标题',row.title],['结果',row.result],['原因',row.reason],
      ]});
    }
    function changePermission(app,group,request){
      const enabled=group?app.group_enabled:app.state==='on';
      const action=group?(enabled?'关闭群消息':'开通群消息'):(enabled?'暂停':app.state==='paused'?'恢复':'开通');
      const id=(group?'group-':'change-')+app.source;
      const explanation=group?(enabled?'关闭后，此应用手动、自动和尚未投递的群消息都会停止。':'开通后，开发者可以为此应用添加接收群。')
        :(enabled?'新的发送请求和等待发送的通知将被拦截。已经交给钉钉的通知无法收回。':'此应用可在发送上限内发送工作通知。');
      const channel=group?'群消息':'个人通知';
      setDialog({title:request?'批准「'+app.name+'」的'+channel+'申请？':action+'「'+app.name+'」',text:explanation+(app.source.startsWith('project:')?' 内测和正式共用此开关。':''),
        action:request?'确认批准':group?(enabled?'确认关闭':'确认开通'):'确认'+action,danger:enabled,focusId:request?'reloadRequests':id,async run(){
          const body=group?{action:'group_permission',source:app.source,enabled:!enabled,expected:enabled}
            :{source:app.source,expected:app.state,state:enabled?'paused':'on'};
          if(request)body.request_revision=request.revision??request.at;
          await api(endpoint,{method:'POST',headers:{'Content-Type':'application/json','X-CSRF':root.dataset.csrf},body:JSON.stringify(body)});
          const refreshed=await loadAccess(true);
          setAccessState(old=>({...old,message:(request?'已批准「'+app.name+'」的'+channel+'申请。':'已'+action+'「'+app.name+'」。')+(refreshed?'':'列表刷新失败，请重新加载。')}));
        }});
    }
    async function submit(){
      if(dialogBusy||!dialog?.run)return;
      const selected=dialog;
      setDialogBusy(true);
      try{await selected.run();}catch(error){await loadAccess(true);setAccessState(old=>({...old,error:error.message}));}
      finally{
        setDialogBusy(false);setDialog(null);requestAnimationFrame(()=>document.getElementById(selected.focusId)?.focus());
      }
    }
    const recordsColumns=[
      {title:'时间',dataIndex:'at',render:stamp}, {title:'来源',dataIndex:'source',render:value=>names[value]||value},
      {title:'收件人',render:(_,row)=>h('div',null,row.name||row.recipient||'无法识别',
        row.work_id&&h('small',{className:'table-sub'},row.work_id),row.name&&row.recipient&&h('small',{className:'table-sub'},row.recipient))},
      {title:'标题（已脱敏）',dataIndex:'title'},{title:'结果',dataIndex:'result',render:badge},
      {title:'操作',render:(_,row)=>h(Button,{type:'link',size:'small',onClick:()=>showDetail(row),
        'aria-label':'查看'+(row.recipient||'此条通知')+'的发送详情'},'详情')},
    ];
    const table=(rows,columns,props={})=>h(Table,{dataSource:rows,...HubComponents.recordTable(columns),size:'small',pagination:false,rowKey:'id',...props});
    const select=(name,label,values)=>h(Select,{value:filter[name],options:values,onChange:value=>change(name,value),'aria-label':label});
    function appLabel(app){
      return h('div',null,h('strong',null,app.name),
        h('small',{className:'table-sub'},app.source.startsWith('project:')?app.source.slice(8).split('|').join(' · '):app.source));
    }
    const requests=access.apps.flatMap(app=>['personal','group'].flatMap(channel=>{
      const request=app.requests?.[channel];
      if(request?.state!=='pending')return [];
      const group=channel==='group';
      return [{id:app.source+':'+channel,app,request,channel,label:group?'群消息':'个人通知',
        ready:group?app.group_enabled===false:app.personal_supported!==false&&app.state==='off'}];
    })).sort((a,b)=>a.request.at-b.request.at);
    function reject({app,channel,label,request}){
      setDialog({title:'拒绝「'+app.name+'」的'+label+'申请？',text:'作者可在「我的发布」重新申请。',
        action:'确认拒绝',danger:true,focusId:'reloadRequests',async run(){
          await api(endpoint,{method:'POST',headers:{'Content-Type':'application/json','X-CSRF':root.dataset.csrf},
            body:JSON.stringify({action:'deny_request',source:app.source,channel,request_revision:request.revision??request.at})});
          await loadAccess(true);
          setAccessState(old=>({...old,message:'已拒绝「'+app.name+'」的'+label+'申请。'}));
        }});
    }
    const requestColumns=[
      {title:'应用',render:(_,r)=>appLabel(r.app)},
      {title:'申请权限',dataIndex:'label'},
      {title:'申请理由',render:(_,r)=>r.request.reason||'未填写'},
      {title:'申请时间',render:(_,r)=>stamp(r.request.at)},
      {title:'操作',render:(_,r)=>h(Space,{wrap:true},
        r.ready?h(Button,{size:'small',type:'primary',onClick:()=>changePermission(r.app,r.channel==='group',r.request)},'批准'):
          h('small',null,'当前版本不支持开通'),
        h(Button,{size:'small',danger:true,onClick:()=>reject(r)},'拒绝'))}
    ];
    const review=h(Button,{size:'small',href:'#requests'},'查看申请');
    const permissionsColumns=[
      {title:'应用',render:(_,app)=>appLabel(app)},
      {title:'个人通知',render:(_,app)=>app.personal_supported===false?'—':
        app.requests?.personal?.state==='pending'?review:
        h(Space,{wrap:true},badge(states[app.state]),h(Button,{size:'small',danger:app.state==='on',id:'change-'+app.source,
          onClick:()=>changePermission(app,false)},app.state==='on'?'暂停':app.state==='paused'?'恢复':'开通'))},
      {title:'群消息',render:(_,app)=>typeof app.group_enabled!=='boolean'?'—':
        app.requests?.group?.state==='pending'?review:
        h(Space,{wrap:true},badge(app.group_enabled?'已开通':'未开通'),h(Button,{size:'small',danger:app.group_enabled,
          id:'group-'+app.source,onClick:()=>changePermission(app,true)},app.group_enabled?'关闭群消息':'开通群消息'))},
    ];
    const actions={'merge':'合并版本权限','remove':'删除应用并撤权','resume':'恢复'};
    const changesColumns=[{title:'时间',dataIndex:'at',render:stamp},{title:'应用',dataIndex:'source',render:value=>names[value]||value},
      {title:'操作',render:(_,event)=>actions[event.action]||(event.state==='paused'?'暂停':'开通')},{title:'操作人',dataIndex:'actor'}];
    const records=h(Card,{size:'small'},
      h(Form,{layout:'inline',className:'hub-filter-form',onFinish:()=>loadRecords(false,filter)},
        select('source','来源应用',[{value:'',label:'全部来源'},...Object.entries(page.sources).map(([value,label])=>({value,label}))]),
        h(Input,{type:'search',value:filter.recipient,placeholder:'收件人姓名、工号或邮箱','aria-label':'收件人',onChange:event=>change('recipient',event.target.value)}),
        select('days','时间范围',options(['90','7','1'],['近 90 天','近 7 天','今天'])),
        select('result','发送结果',[{value:'',label:'全部结果'},...page.results.map(value=>({value,label:value}))]),
        h(Button,{onClick:clear},'重置筛选')),
      h('div',{className:'hub-table-heading'},h('h2',null,'发送明细'),h(Space,null,
        h('small',{role:'status'},(page.next?'已显示 ':'共 ')+page.rows.length+' 条'),
        h(Button,{onClick:()=>loadRecords(false)},'刷新记录'))),
      recordState.error&&h(Alert,{type:'error',message:recordState.error,action:h(Button,{onClick:()=>loadRecords(false)},'重新加载')}),
      table(page.rows,recordsColumns,{loading:recordState.busy,rowKey:row=>row.id??[row.at,row.source,row.recipient,row.title].join('|'),
        locale:{emptyText:h(Empty,{image:Empty.PRESENTED_IMAGE_SIMPLE,description:'没有符合条件的记录。'},
        h(Button,{type:'link',onClick:clear},'清除筛选'))}}),
      page.next&&h(Button,{onClick:()=>loadRecords(true),loading:recordState.busy},'加载更早记录'),
      h('p',{className:'hub-page-note'},'发送记录保留 90 天。仅保存脱敏标题。'));
    const feedback=h(React.Fragment,null,
      h('p',{role:'status',id:'accessStatus'},accessState.message),
      accessState.error&&h(Alert,{type:'error',message:accessState.error,action:h(Button,{onClick:()=>loadAccess()},'重新加载')}));
    const applications=h(Card,{size:'small',id:'notice-requests',title:'待审批 · '+requests.length,
      extra:h(Button,{id:'reloadRequests',onClick:()=>loadAccess(),loading:accessState.busy},'刷新')},
      h('p',null,'个人通知和群消息分别审批，内测和正式版共用。'),feedback,
      table(requests,requestColumns,{loading:accessState.busy,tableLayout:'fixed',
        onRow:r=>({'data-source':r.app.source,'data-channel':r.channel}),
        locale:{emptyText:h(Empty,{image:Empty.PRESENTED_IMAGE_SIMPLE,description:'暂无待审批的通知申请'})}}));
    const permissions=h('div',{className:'hub-panel-stack'},
      h(Card,{size:'small',title:h('h2',null,'应用发送权限')},h('p',null,'同一应用的内测和正式版共用权限，新应用默认关闭。'),
        feedback,
        h('div',{id:'apps'},table(access.apps,permissionsColumns,{rowKey:'source',onRow:()=>({className:'app'}),loading:accessState.busy}))),
      h(Card,{size:'small',title:'个人工作通知的发送上限'},
        '任意 10 分钟内，每个应用最多发送 30 条。所有业务应用向同一人合计最多发送 5 条。中枢系统通知单独统计。'),
      h(Card,{size:'small',title:'权限操作记录'},table(access.changes,changesColumns,
        {rowKey:(row,index)=>row.id??[row.at,row.source,row.actor,index].join('|')})));
    return h(React.Fragment,null,h(Tabs,{activeKey:tab,destroyOnHidden:true,tabBarGutter:22,
      onChange:value=>{location.hash=value;},items:[{key:'records',label:'发送记录',children:records},
        {key:'requests',label:'应用申请',children:applications},
        {key:'access',label:'应用权限',children:permissions}]}),
      h(Modal,{centered:true,open:!!dialog,title:dialog?.title,maskClosable:false,closable:!dialogBusy,onCancel:()=>{if(!dialogBusy)setDialog(null);},
        okText:dialog?.action||'关闭',cancelText:'取消',onOk:dialog?.run?submit:()=>setDialog(null),confirmLoading:dialogBusy,
        okButtonProps:{id:'confirm',danger:dialog?.danger},cancelButtonProps:{autoFocus:true,style:dialog?.run?undefined:{display:'none'}}},
        h('div',{id:'dialogBody'},dialog?.items?h(Descriptions,{column:1,size:'small',items:dialog.items.map(([label,children])=>({key:label,label,children}))}):dialog?.text)));
  }
  HubComponents.mount(root,h(App));
});
