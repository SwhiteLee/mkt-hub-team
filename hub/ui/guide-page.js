HubNavigation.register('guide', ({ query, signal }) => {
  HubAccount.current().then(user=>{
    if(signal.aborted || !['admin','developer'].includes(user.role))return;
    const link=query('#guide-return');
    link.href=(user.management_origin||'')+'/hub/me';
    link.hidden=false;
  });
  const h=React.createElement;
  const {Button,Card,Collapse,Steps}=antd;
  const {content,mount}=HubComponents;
  const layout=query('.guide-layout');
  const panels=[...layout.querySelectorAll('.guide-panel')];
  let timer;
  async function copy(text){
    const status=query('#toast');
    try{await navigator.clipboard.writeText(text);status.textContent='指令已复制';}
    catch{status.textContent='复制失败，请手动选择文字复制。';}
    status.classList.add('show');
    clearTimeout(timer);timer=setTimeout(()=>status.classList.remove('show'),2200);
  }
  function steps(panel){
    return h(Steps,{direction:'vertical',size:'small',current:0,items:[...panel.querySelectorAll('ol > li')].map(step=>({
      title:step.querySelector('h3').textContent,
      description:h('div',null,...[...step.children].slice(1).map((piece,index)=>{
        if(piece.matches('.say')){
          const text=piece.querySelector('q').textContent;
          return h('div',{key:index,className:'guide-command'},h('q',null,text),h(Button,{size:'small',onClick:()=>copy(text)},'复制'));
        }
        return h(React.Fragment,{key:index},...content(piece.outerHTML));
      })),
    }))});
  }
  function existing(panel){
    const copyText=panel.querySelector('q').textContent;
    return h(React.Fragment,null,h('p',null,panel.querySelector('p').textContent),
      h('div',{className:'guide-command'},h('q',null,copyText),h(Button,{onClick:()=>copy(copyText)},'复制指令')));
  }
  function basics(panel){return [...panel.children].slice(1).flatMap(entry=>content(entry.outerHTML));}
  function faq(panel){
    return h(Collapse,{ghost:true,items:[...panel.querySelectorAll('details')].map((entry,index)=>({
      key:index,label:entry.querySelector('summary').textContent,children:content(entry.querySelector('p').outerHTML),
    }))});
  }
  function card(panel,key,body){return h(Card,{key,size:'small',title:panel.querySelector('h2').textContent},body(panel));}
  mount(layout,h(React.Fragment,null,
    h('div',{className:'hub-panel-stack'},card(panels[0],'existing',existing),card(panels[1],'new',steps)),
    h('div',{className:'hub-panel-stack'},card(panels[2],'types',basics),card(panels[3],'faq',faq))));
});
