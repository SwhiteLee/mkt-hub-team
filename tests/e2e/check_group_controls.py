"""用本机无头 Edge 验证两个真实模板。离线接口只在临时测试页面里生效。
运行前把 TEMP、TMP、TMPDIR 指向本项目的 K 盘测试目录。
"""
import html
import os
import re
import subprocess
import tempfile
import sys
from pathlib import Path

HUB = Path(__file__).resolve().parents[2] / "hub"
EDGE = Path(os.environ.get("EDGE_EXE", r"C:\Program Files (x86)\Microsoft\Edge\Application\msedge.exe"))
FIXTURE = r"""
const calls = [], groups = [], fixtureApp = 'lab-fixture';
let pickerAllowed = false, showPicker = false;
let enabled = true, defaultID = '', outcome = 'accepted', readFails = false;
const app = {id:fixtureApp, name:'样例应用', owner_slug:'owner',slug:'fixture',stage:'lab',status:'draft',type:'python'};
window.fetch = async (input, init={}) => {
  const url = new URL(input, 'https://fixture.invalid');
  const body = init.body ? JSON.parse(init.body) : {};
  const action = body.action;
  calls.push({url:url.pathname, search:url.search, body, csrf:init.headers?.['X-CSRF']});
  const result = (data,status=200) => new Response(JSON.stringify(data),{status});
  if (url.pathname==='/hub/api/mine' && !url.searchParams.has('op')) return result({name:'开发者',csrf:'fixture',apps:[app,{...app,id:'fixture-download',slug:'download',name:'下载包',type:'download'}]});
  if (url.pathname==='/admin/api/notices') {
    if(action==='group_permission') {enabled=body.enabled;return result({ok:true});}
    return result({apps:[{source:'project:owner|fixture',name:app.name,state:'on',group_enabled:enabled},
      {source:'project:owner|static',name:'静态应用',state:'off',group_enabled:false,personal_supported:false},
      {source:'service:workbench',name:'工作台',state:'on'}],changes:[]});
  }
  if(url.pathname!=='/hub/api/mine'||url.searchParams.get('op')!=='group-notices') throw Error('意外请求');
  if(!action) {
    if(url.searchParams.get('app')!==fixtureApp) throw Error('应用错误');
    if(readFails) return result({ok:false,message:'群列表暂时不可用'},503);
    return result({ok:true,enabled,native_picker:showPicker,groups,default_id:defaultID});
  }
  if(body.app!==fixtureApp || init.headers['X-CSRF']!=='fixture') throw Error('缺少应用或表单校验');
  if(!enabled) return result({ok:false,message:'已撤权'},403);
  if(action==='picker_config') return result({ok:true,config:{corpId:'demo-corp'}});
  if(action==='bind_selected' && pickerAllowed){groups.push({id:body.group_id,name:'发发发'});return result({ok:true,name:'发发发'});}
  if(action==='bind_selected') return result({ok:false,message:'无法核验群成员，接收群尚未添加。'},409);
  if(action==='bind') return result({ok:true,command:'绑定 示例口令',expires_in:600});
  if(action==='default') {defaultID=body.group_id;return result({ok:true});}
  if(action==='test'&&outcome==='retryable') return result({ok:false,status:'failed',retryable:true,message:'连接暂不可用'},503);
  if(action==='test') return result({ok:outcome==='accepted',status:outcome},outcome==='failed'?403:200);
  throw Error('操作错误');
};
"""
HELPERS = r"""
const q = s => document.querySelector(s);
const find = (s, f) => [...document.querySelectorAll(s)].find(f);
const btn = t => find('button', b => b.textContent.trim()===t && !b.closest('[hidden]') && b.getClientRects().length);
const click = t => {const b=btn(t);if(!b||b.disabled)throw Error('按钮不可用 '+t);b.click();};
const wait = async f => {for(let i=0;i<60;i++){if(f())return;await new Promise(r=>setTimeout(r,20));}throw Error('等待失败 '+f);};
const check = (v,msg) => {if(!v)throw Error(msg);};
"""
MINE = r"""
await wait(()=>q('[data-group-notices]'));
check(!q('[data-group-notices="fixture-download"]'),'下载包不显示群通知');
readFails=true;q('[data-group-notices]').click();
await wait(()=>q('#group-status').textContent.includes('暂时不可用')&&!btn('重新获取').disabled);
readFails=false;click('重新获取');
await wait(()=>document.body.innerText.includes('还没有给这个应用添加接收群'));
check(q('#group-picker').hidden && btn('添加接收群'),'普通应用继续使用原群通知入口');
showPicker=true;click('重新获取');
await wait(()=>btn('选择钉钉群')&&!btn('选择钉钉群').disabled);
window.dd={env:{platform:'android'},config(){},ready(cb){cb();},error(){},biz:{chat:{chooseConversationByCorpId(options){
  check(options.isAllowCreateGroup===false && options.filterNotOwnerGroup===false,'选群范围错误');
  options.onSuccess({chatId:'chat123',openConversationId:'cidABC',title:'发发发'});
}}}};
click('选择钉钉群');
await wait(()=>q('#group-receipt').textContent.includes('无法核验群成员'));
check(q('#group-receipt').textContent.includes('发发发') && !q('#group-choice .ant-select-selection-item'),'选群未核验时不应进入可发列表');
check(!calls.some(c=>['test','bind'].includes(c.body.action)),'原生选群不应试发或生成口令');
const choose=window.dd.biz.chat.chooseConversationByCorpId;
window.dd.biz.chat.chooseConversationByCorpId=o=>o.onCancel();
click('选择钉钉群');await wait(()=>q('#group-status').textContent.includes('已取消'));
check(calls.filter(c=>c.body.action==='bind_selected').length===1,'取消不应提交绑定');
window.dd.biz.chat.chooseConversationByCorpId=choose;pickerAllowed=true;
click('选择钉钉群');await wait(()=>q('#group-choice').textContent.includes('发发发'));
check(!calls.some(c=>c.body.action==='test'||c.body.action==='default'),'绑定不应发送或设为默认');
groups.length=0;
click('用群口令添加');
await wait(()=>document.body.innerText.includes('绑定 示例口令'));
check(!calls.find(c=>c.body.action==='bind').body.group_id,'不能手填原始群编号');
groups.push({id:'g-aa',name:'同名群'},{id:'g-aa',name:'同名群'},{id:'g-bb',name:'同名群'});
click('重新获取');
await wait(()=>q('#group-choice .ant-select:not(.ant-select-disabled)'));
const select=q('#group-choice input');
select.focus();
select.dispatchEvent(new KeyboardEvent('keydown',{key:'ArrowDown',keyCode:40,which:40,bubbles:true}));
await wait(()=>find('.ant-select-item-option',item=>item.textContent.includes('g-bb')));
check(find('.ant-select-item-option',item=>item.textContent.includes('g-aa')),'同名群要能区分');
find('.ant-select-item-option',item=>item.textContent.includes('g-bb')).click();
click('设为默认通知群');
await wait(()=>defaultID==='g-bb' && !btn('发送测试消息').disabled);
check(!calls.some(c=>c.body.action==='test'),'保存默认群不应试发');
for(const [outcomeValue,button,result] of [
  ['accepted','发送测试消息','钉钉已受理'],['unknown','发送测试消息','结果未知'],
  ['accepted','核对上次回执','钉钉已受理'],['failed','发送测试消息','已拒绝']
]) {
  outcome=outcomeValue;
  const trigger=btn(button);click(button);trigger.click();
  await wait(()=>q('#group-receipt').textContent.includes(result));
}
const tests=calls.filter(c=>c.body.action==='test');
check(tests.length===4 && tests.every(c=>c.body.group_id==='g-bb'&&c.body.request_id)
  && tests[1].body.request_id===tests[2].body.request_id
  && new Set(tests.map(c=>c.body.request_id)).size===3,'核对未知回执时必须沿用原请求');
await wait(()=>!btn('重新获取').disabled);
const sent=()=>calls.filter(c=>c.body.action==='test');
outcome='retryable';click('发送测试消息');
await wait(()=>q('#group-receipt').textContent.includes('尚未发出')&&btn('重试本次发送'));
const original=sent().at(-1).body.request_id;
click('关闭');await wait(()=>!q('#group-dialog').open);
q('[data-group-notices]').click();
await wait(()=>btn('重试本次发送')&&!btn('重试本次发送').disabled);
outcome='unknown';click('重试本次发送');
await wait(()=>btn('我已核对群消息'));
check(sent().at(-1).body.request_id===original,'可重试失败必须复用原编号');
const count=sent().length;
click('我已核对群消息');
check(document.body.innerText.includes('下一次')&&document.body.innerText.includes('新消息'),'结束前需说明下次另发新消息');
click('继续核对');
check(btn('核对上次回执')&&sent().length===count,'取消结束不能修改编号或发送');
click('我已核对群消息');click('结束本次核对');
await wait(()=>btn('发送测试消息')&&!btn('我已核对群消息'));
check(sent().length===count,'核对结束仅清除本地记录');
outcome='accepted';click('发送测试消息');
await wait(()=>q('#group-receipt').textContent.includes('钉钉已受理'));
check(sent().length===count+1&&sent().at(-1).body.request_id!==original,'同群下一次试发使用新的编号');
enabled=false;click('重新获取');
await wait(()=>btn('用群口令添加')?.disabled || !btn('用群口令添加'));
check(q('#group-choice input').disabled && !document.body.innerText.includes('绑定 示例口令'),'撤权后清理列表和口令');
check(document.documentElement.scrollWidth<=innerWidth,'页面横向溢出');
"""
ADMIN = r"""
location.hash='access';
await wait(()=>q('#apps .app'));
const staticRow=find('#apps .app',row=>row.textContent.includes('静态应用'));
check(staticRow && staticRow.querySelectorAll('button').length===1 && staticRow.querySelector('button').textContent==='开通群消息','静态应用只展示群开关');
const serviceRow=find('#apps .app',row=>row.textContent.includes('工作台'));
check(serviceRow && serviceRow.querySelectorAll('button').length===1,'固定服务保留个人通知开关');
const button=find('button',b=>b.textContent==='关闭群消息');
check(button,'缺少独立的群消息授权');
button.click();await wait(()=>q('[role=dialog] #confirm'));
q('#confirm').click();
await wait(()=>calls.some(c=>c.body.action==='group_permission')&&q('#apps .app').innerText.includes('开通群消息'));
const change=calls.find(c=>c.body.action==='group_permission');
check(change.body.expected===true && change.body.enabled===false && change.body.source==='project:owner|fixture','按应用比较旧授权');
check(!calls.some(c=>c.search.includes('group-notices')),'管理端不读取群列表');
check(document.documentElement.scrollWidth<=innerWidth,'管理页面横向溢出');
"""


def run(template, checks, width, folder):
    source = (HUB / template).read_text(encoding="utf-8")
    sys.path.insert(0, str(HUB))
    from webui import assets

    for marker in ("HUB_HEADER", "HUB_CONSOLE"):
        source = source.replace("{{"+marker+"}}", "")
    source = source.replace("{{CSRF}}", "fixture")
    source = source.replace("{{HUB_ASSETS}}", assets(page=Path(template).stem).replace("/hub/ui/", (HUB / "ui").as_uri()+"/"))
    source = re.sub(r'<meta http-equiv="Content-Security-Policy"[^>]*>', "", source)
    source = source.replace("</head>", "<script>"+FIXTURE+"</script></head>", 1)
    source += "<script>(async()=>{try{" + HELPERS + f"check(innerWidth==={width},'视口不符');" + checks + """
      parent.postMessage('PASS','*');
    }catch(error){parent.postMessage(error.message,'*');}})();</script>"""
    source = ('<!doctype html><meta charset="utf-8"><body>'
              '<script>onmessage=e=>{if(e.source===frames[0])document.body.dataset.testResult=e.data;}</script>'
              f'<iframe style="width:{width}px;height:780px;border:0" srcdoc="{html.escape(source)}"></iframe>')
    target = folder / template
    target.write_text(source, encoding="utf-8")
    url = target.as_uri() + ("#access" if template == "notices.html" else "")
    proc = subprocess.run([
        str(EDGE), "--headless=new", "--disable-background-networking", "--disable-extensions",
        "--no-first-run", "--disable-gpu", "--disable-sync",
        f"--user-data-dir={folder / 'profile'}", f"--disk-cache-dir={folder / 'cache'}",
        f"--window-size={width},900", "--virtual-time-budget=8000", "--dump-dom", url,
    ], stdout=subprocess.PIPE, stderr=subprocess.DEVNULL, timeout=45, check=True)
    match = re.search(r'data-test-result="([^"]*)"', proc.stdout.decode("utf-8", errors="replace"))
    result = html.unescape(match[1]) if match else "没有取得浏览器结果"
    print(template, width, result)
    return result == "PASS"


if __name__ == "__main__":
    temp = Path(os.environ["TEMP"]).resolve()
    if os.name == "nt" and temp.drive.upper() != "K:":
        raise SystemExit("请把临时目录设在 K 盘项目目录")
    with tempfile.TemporaryDirectory(dir=temp, ignore_cleanup_errors=True) as sandbox:
        passed = [run(page, test, width, Path(sandbox)) for page,test in
                  [("me.html", MINE), ("notices.html", ADMIN)] for width in (390, 1024)]
    raise SystemExit(0 if all(passed) else 1)
