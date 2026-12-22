HubNavigation.register('log', ({ query }) => {
  const { createElement:h, useEffect, useRef, useState } = React;
  const { Alert, Button, Card, DatePicker, Form, Input, Select, Table, Tag } = antd;
  const defaults={range:'7',dates:null,user:'',source:'',action:'',q:''};
  const ranges=[['today','今天'],['7','最近 7 天'],['30','最近 30 天'],['month','本月'],['all','全部'],['custom','自定义日期']];
  const utcDay=date=>date.toISOString().slice(0,10);
  function params(filter,extra={}){
    const now=new Date();
    let start='',end='';
    if(filter.range==='today')start=utcDay(now);
    if(filter.range==='7')start=utcDay(new Date(now-6*864e5));
    if(filter.range==='30')start=utcDay(new Date(now-29*864e5));
    if(filter.range==='month')start=utcDay(now).slice(0,8)+'01';
    if(filter.range==='custom'&&filter.dates){
      start=filter.dates[0].format('YYYY-MM-DD');end=filter.dates[1].add(1,'day').format('YYYY-MM-DD');
    }
    return new URLSearchParams({start:start?start+'T00:00:00':'',end:end?end+'T00:00:00':'',user:filter.user,
      source:filter.source,action:filter.action,q:filter.q.trim(),...extra});
  }
  function LogPage(){
    const [filter,setFilter]=useState(defaults);
    const [criteria,setCriteria]=useState(defaults);
    const [data,setData]=useState({rows:[],people:[],facets:{user:[],source:[],action:[]},names:{},total:0});
    const [busy,setBusy]=useState(false),[error,setError]=useState('');
    const request=useRef(0),timer=useRef(0);
    useEffect(()=>{HubTheme.holdFirstPaint(load());return()=>{request.current++;};},[criteria]);
    useEffect(()=>()=>clearTimeout(timer.current),[]);
    function change(key,value){
      const next={...filter,[key]:value};
      clearTimeout(timer.current);
      setFilter(next);
      if(key==='q')timer.current=setTimeout(()=>setCriteria(next),300);
      else setCriteria(next);
    }
    async function load(append=false){
      const id=++request.current;
      const offset=append?data.rows.length:0;
      setBusy(true);setError('');
      try{
        const response=await fetch('/log/api?'+params(criteria,{offset,limit:300}));
        if(response.status===401||response.status===403){location.reload();return;}
        if(!response.ok)throw Error('暂时无法读取操作记录。');
        const next=await response.json();
        if(id!==request.current)return;
        setData(previous=>({...next,names:next.names||{},rows:append?[...previous.rows,...next.rows]:next.rows}));
      }catch(problem){if(id===request.current)setError(problem.message);}
      finally{if(id===request.current)setBusy(false);}
    }
    const menu=(key,label,entries)=>h(Select,{value:filter[key],options:entries.map(([value,label])=>({value,label})),
      onChange:value=>change(key,value),'aria-label':label});
    function person(user){
      if(!user||user==='（没登录）')return '（没登录）';
      return h('div',null,data.names[user]||user.split('@')[0],h('small',{className:'table-sub'},user));
    }
    function points(values){
      const items=Object.entries(values||{});
      return items.length?h('div',null,...items.map(([key,value])=>h(Tag,{key},key+' '+value))):'—';
    }
    const columns=[
      {title:'时间',dataIndex:'at',render:value=>value.replace('T',' ')},{title:'姓名',dataIndex:'user',render:person},
      {title:'电脑地址',dataIndex:'ip'},{title:'来源',dataIndex:'source',render:value=>h(Tag,null,value)},{title:'操作',dataIndex:'action'},
      {title:'内容',render:(_,row)=>h('div',null,row.what,row.detail?.size?h('small',{className:'table-sub'},
        '（'+(row.detail.size/1048576).toFixed(1)+' MB）'):null,row.detail?.['原因']&&h('small',{className:'table-sub'},'原因：'+row.detail['原因']))},
      {title:'积分 / 次数',dataIndex:'points',render:points},
    ];
    const peopleColumns=[{title:'人员',dataIndex:'user',render:person},{title:'操作次数',dataIndex:'count'},
      {title:'下载',dataIndex:'download'},{title:'生成 / 解析',dataIndex:'make'},{title:'积分 / 次数',dataIndex:'points',render:points},
      {title:'来源数',dataIndex:'sources'}];
    const table=(rows,columns,props)=>h(Table,{size:'small',pagination:false,...HubComponents.recordTable(columns),dataSource:rows,
      loading:busy,locale:{emptyText:'这段时间没有记录'},...props});
    return h('div',{className:'hub-panel-stack'},
      h('div',{className:'page-head'},h('div',null,h('h1',null,'操作记录'),h('p',null,'按当前筛选条件导出记录。')),
        h(Button,{id:'csv',href:'/log/export.csv?'+params(filter),icon:HubIcon('Download')},'导出 CSV')),
      h(Card,{size:'small'},h(Form,{layout:'inline',className:'hub-filter-form',onFinish:()=>setCriteria({...filter})},
        menu('range','时间范围',ranges),filter.range==='custom'&&h(DatePicker.RangePicker,{value:filter.dates,
          placeholder:['开始日期','结束日期'],onChange:dates=>change('dates',dates)}),
        menu('user','人员',[['','所有人'],...data.facets.user.map(value=>[value,data.names[value]?data.names[value]+' '+value:value])]),
        menu('source','来源',[['','全部来源'],...data.facets.source.map(value=>[value,value])]),
        menu('action','动作',[['','全部操作'],...data.facets.action.map(value=>[value,value])]),
        h(Input,{type:'search',value:filter.q,'aria-label':'搜索记录',placeholder:'搜索内容',
          onChange:event=>change('q',event.target.value)}),
        h(Button,{onClick:()=>{clearTimeout(timer.current);setFilter(defaults);setCriteria(defaults);}},'重置筛选'))),
      error&&h(Alert,{type:'error',message:error,action:h(Button,{onClick:()=>load()},'重试')}),
      h(Card,{title:'按人汇总',size:'small',extra:h('span',{id:'ptotal'},data.people.length+' 人')},
        h('div',{id:'people'},table(data.people,peopleColumns,{rowKey:'user'}))),
      h(Card,{title:'明细',size:'small',extra:h('span',{id:'total'},'共 '+data.total+' 条')},
        h('div',{id:'rows'},table(data.rows,columns,{rowKey:(row,index)=>row.id??[row.at,row.user,row.action,index].join('|')})),
        data.rows.length<data.total&&h(Button,{id:'next',onClick:()=>load(true),loading:busy},'加载更多')));
  }
  HubComponents.mount(query('#log-root'),h(LogPage));
});
