// Only against tests/e2e/serve.py and its isolated headless browser.
import {generateKeyPairSync,createHash,sign,randomBytes} from 'node:crypto';
import assert from 'node:assert/strict';

const ctl=async (path)=>{const r=await fetch('http://127.0.0.1:8766'+path); assert.equal(r.status,200);return r.json();};
const set=async (path,value)=>ctl('/set?path='+path+'&value='+encodeURIComponent(JSON.stringify(value)));
const owner='owner@example.test', app='ad-account-pool';
await set('admin_split',true);
await set('apps.'+app,{id:app,slug:app,stage:'live',type:'python',status:'listed',port:9150,
    owner_email:owner,owner_name:'模拟负责人',owner_slug:'example',name:'模拟账号池',desc:'设备授权测试',group:'测试'});
async function register(v){
const {publicKey,privateKey}=generateKeyPairSync('ed25519');
const der=publicKey.export({format:'der',type:'spki'});
const device=createHash('sha256').update(der).digest('hex');
const payload=Buffer.from(JSON.stringify({v,app,hub_stage:'live',pool_env:'lab',scope:'pool.rebind.recovery',
    ...(v===1?{account_ids:[19]}:{account_scope:'eligible_guangdada'}),
    device,grant:'',ticket:'',ts:Math.floor(Date.now()/1000),nonce:randomBytes(16).toString('base64url'),
    operation:'register',input:{public_key:der.toString('base64url')}})).toString('base64url');
const signature=sign(null,Buffer.from('MKT-DEVICE-V'+v+'.'+payload),privateKey).toString('base64url');
const registration=await fetch('http://127.0.0.1:8765/hub/device/rebind',{method:'POST',
    headers:{'Content-Type':'application/json'},body:JSON.stringify({payload,signature})});
assert.equal(registration.status,200);
return device;
}
const device=await register(2);
const scope='当前及以后新增的合资格广大大共享/专用账号';
const tabs=await (await fetch('http://127.0.0.1:9333/json/list')).json();
const ws=new WebSocket(tabs.find(tab=>tab.type==='page'&&tab.url==='about:blank').webSocketDebuggerUrl);
await new Promise(resolve=>ws.onopen=resolve);
let id=0;
const queue=new Map(),exceptions=[];
ws.onmessage=({data})=>{
    const r=JSON.parse(data);
    if(r.method==='Runtime.exceptionThrown')exceptions.push(r.params.exceptionDetails.text);
    if(queue.has(r.id)){queue.get(r.id)(r.result);queue.delete(r.id);}
};
const send=(method,params={})=>new Promise(resolve=>{queue.set(++id,resolve);ws.send(JSON.stringify({id,method,params}));});
const ev=async expression=>(await send('Runtime.evaluate',{expression,returnByValue:true}))?.result?.value;
const wait=async expr=>{
    for(let i=0;i<90;i++){
        if(await ev("Boolean("+expr+")"))return;
        await new Promise(resolve=>setTimeout(resolve,100));
    }
    throw Error('Timed out on '+expr.slice(0,60)+' '+await ev("location.pathname+' '+location.hash+' '+!!document.querySelector('#rebind-devices')"));
};
async function as(email){
    await send('Network.clearBrowserCookies');
    const sid=(await ctl('/login?email='+email)).sid.split('=')[1];
    await send('Network.setCookie',{name:'hub_sid',value:sid,domain:'127.0.0.1',path:'/'});
    await send('Page.navigate',{url:'http://localhost:8765/admin/#s-admins'});
    await wait("location.hostname==='localhost' && document.querySelector('#admins')?.textContent.includes('站负责人')");
}
const box="document.querySelector('#rebind-devices')";
const btn=label=>"Array.from("+box+".querySelectorAll('button')).find(e=>!e.disabled&&e.textContent.includes('"+label+"'))";
const modal="document.querySelector('.hub-action-modal .ant-modal-wrap:not(.ant-modal-hidden) .ant-btn-primary')";
try{
    await send('Runtime.enable');await send('Network.enable');
    await send('Emulation.setDeviceMetricsOverride',{width:390,height:844,deviceScaleFactor:1,mobile:true});
    await as(owner);
    await wait(btn('批准设备'));
    assert.ok(await ev(box+".innerText.includes('"+device+"')"));
    assert.ok(await ev(box+".innerText.includes('"+scope+"')"));
    assert.ok(await ev(box+".offsetWidth>0 && document.documentElement.scrollWidth<=innerWidth+1"));
    console.log('通过  390px 负责人可以核对完整指纹，无横向溢出');
    await ev(btn('批准设备')+'.click()');
    await wait(modal);
    assert.ok(await ev(modal+".closest('.ant-modal').innerText.includes('"+scope+"')"));
    await ev(modal+'.click()');
    await wait(btn('撤销授权'));
    console.log('通过  首次批准明确包含未来合资格账号');
    assert.ok(await ev(box+".innerText.includes('周期维护未授权')"));
    await ev(btn('授权周期维护')+'.click()');
    await wait(modal);
    assert.ok(await ev(modal+".closest('.ant-modal').innerText.includes('"+device+"')"));
    assert.ok(await ev(modal+".closest('.ant-modal').innerText.includes('"+scope+"')"));
    await ev(modal+'.click()');
    await wait(btn('撤回周期维护'));
    assert.ok(await ev(box+".innerText.includes('周期维护已授权')"));
    assert.ok(await ev("document.documentElement.scrollWidth<=innerWidth+1"));
    await send('Page.reload',{ignoreCache:true});
    await wait(btn('撤回周期维护'));
    await ev(btn('撤回周期维护')+'.click()');
    await wait(modal);
    assert.ok(await ev(modal+".closest('.ant-modal').innerText.includes('失效恢复')"));
    await ev(modal+'.click()');
    await wait(btn('授权周期维护'));
    assert.ok(await ev('Boolean('+btn('撤销授权')+')'));
    console.log('通过  周期维护单独授权、刷新和撤回，保留失效恢复');
    const old=await register(1);
    await ev(btn('刷新设备')+'.click()');
    await wait(box+".innerText.includes('"+old+"')");
    assert.ok(await ev(box+".innerText.includes('仅限广大大 19 号')"));
    assert.equal(await ev('Boolean('+btn('批准设备')+')'),false);
    console.log('通过  v1 单号与 v2 授权范围分列，已授权时不可再批准');
    await send('Emulation.setDeviceMetricsOverride',{width:1366,height:768,deviceScaleFactor:1,mobile:false});
    await send('Page.reload',{ignoreCache:true});
    await wait(btn('撤销授权'));
    await ev(btn('撤销授权')+'.click()');
    await wait(modal);
    await ev(modal+'.click()');
    await wait(btn('批准设备'));
    console.log('通过  桌面刷新后可撤销');
    await ev(btn('批准设备')+'.click()');
    await wait(modal);
    assert.ok(await ev(modal+".closest('.ant-modal').innerText.includes('仅限广大大 19 号')"));
    await ev(modal+'.click()');
    await wait(btn('撤销授权'));
    assert.ok(await ev("!"+box+".innerText.includes('"+scope+"')"));
    assert.equal(await ev('Boolean('+btn('授权周期维护')+')'),false);
    console.log('通过  撤销后可批准独立的 v1 申请，仅限 19 号');
    await send('Page.navigate',{url:'about:blank'});await wait("location.href==='about:blank'");
    await as('boss@bolegames.com');
    assert.equal(await ev("!!"+box),false);
    assert.deepEqual(exceptions,[]);
    console.log('通过  普通管理员没有设备入口，无脚本异常');
}finally{ws.close();}
