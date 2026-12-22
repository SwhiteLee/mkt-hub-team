'use strict';
// Local pool fixture only. No credentials, tickets or browser data cross this test IPC.
const assert = require('node:assert/strict');
const {randomBytes} = require('node:crypto');
const {createInterface} = require('node:readline');
const [clientPath, testOrigin] = process.argv.slice(2);
assert.match(testOrigin, /^http:\/\/127\.0\.0\.1:\d+$/);
const {DeviceClient, generateIdentity, signEnvelope} = require(clientPath);
const input = createInterface({input:process.stdin})[Symbol.asyncIterator]();
async function checkpoint(stage, fields={}) {
  process.stdout.write(JSON.stringify({stage,...fields})+'\n');
  assert.equal((await input.next()).value,'continue');
}
async function run(){
  const identity = generateIdentity(2);
  let decision;
  const client = new DeviceClient(identity,{testOrigin,onMetadata: async m=>{
    decision={device:m.device,grant:m.grant};
  }});
  const maintenance = (op,data={})=>client.call(op,data,{maintenance:true});
  try{
    await client.register();
    await checkpoint('pending',decision);
    await client.ensureTicket();
    assert.equal(client.maintenanceEnabled,false);
    await assert.rejects(maintenance('read'),{code:'maintenance_disabled'});
    await checkpoint('approved');
    await client.renew();
    assert.equal(client.maintenanceEnabled,true);
    const read=await maintenance('read');
    assert.equal(read.status,200);
    assert.deepEqual(read.data.accounts.map(x=>[x.account_id,x.purpose]),[[19,'maintenance']]);
    const req={account_id:19,registered_ids:[19,20],request_id:randomBytes(16).toString('hex')};
    assert.equal((await client.call('claim',req)).status,409);
    const job=await maintenance('claim',req);
    assert.equal(job.status,200);
    const job_id=job.data.job_id;
    assert.equal((await client.call('heartbeat',{job_id})).status,404);
    assert.equal((await maintenance('heartbeat',{job_id})).status,200);
    const save={job_id,identity:job.data.login,bundle:{cookies:[{
      name:'user-token',value:'fictional-device-cookie',domain:'.guangdada.net',path:'/',secure:true
    }]}};
    const ticket=client.ticket;
    const firstGrant=client.maintenanceGrant;
    assert.match(firstGrant,/^[0-9a-f]{32}$/);
    assert.notEqual(firstGrant,client.grant);
    await checkpoint('inflight');
    await assert.rejects(maintenance('save',save),{code:'maintenance_disabled',status:403});
    assert.equal(client.ticket,ticket);
    assert.equal((await client.call('read')).status,200);
    await checkpoint('restore');
    await client.renew();
    assert.equal(client.maintenanceEnabled,true);
    assert.notEqual(client.maintenanceGrant,firstGrant);
    assert.notEqual(client.ticket,ticket);
    await assert.rejects(client.call('save',save,{maintenance:true,maintenanceGrant:firstGrant}),
      {code:'maintenance_disabled'});
    // Verify the hub independently of the client's local round lock.
    for(const [grant,proof,status,code] of [
      [firstGrant,ticket,403,'maintenance_disabled'],
      [firstGrant,client.ticket,403,'maintenance_disabled'],
      [client.maintenanceGrant,ticket,401,'expired']
    ]){
      const envelope=signEnvelope(client.identity,'save',save,{grant,ticket:proof,maintenance:true});
      const response=await fetch(testOrigin+'/hub/device/rebind',{method:'POST',
        headers:{'Content-Type':'application/json'},body:JSON.stringify(envelope),
        redirect:'error',credentials:'omit',signal:AbortSignal.timeout(12000)});
      assert.equal(response.status,status);
      assert.equal((await response.json()).error,code);
    }
    assert.deepEqual((await maintenance('read')).data.jobs,[]);
    assert.equal((await maintenance('claim',req)).status,409);
    assert.equal((await maintenance('heartbeat',{job_id})).status,404);
    assert.equal((await maintenance('save',save)).status,404);
    assert.equal((await client.call('read')).status,200);
    await checkpoint('expire');
    const afterTimeout=(await maintenance('read')).data;
    assert.deepEqual(afterTimeout.jobs,[]);
    assert.ok(!afterTimeout.accounts.some(x=>x.account_id===19));
    assert.equal((await maintenance('save',save)).status,404);
    await checkpoint('next');
    const next=(await maintenance('read')).data;
    assert.deepEqual(next.accounts.map(x=>x.account_id),[37]);
    const fresh=await maintenance('claim',{account_id:37,registered_ids:[19,20,37],
      request_id:randomBytes(16).toString('hex')});
    assert.equal(fresh.status,200);
    const current={...save,job_id:fresh.data.job_id,identity:fresh.data.login};
    assert.equal((await maintenance('save',current)).data.status,'succeeded');
    await checkpoint('pooloff');
    await assert.rejects(maintenance('read'),{code:'maintenance_disabled',status:403});
    assert.equal((await client.call('read')).status,200);
    await checkpoint('revoke');
    await assert.rejects(client.renew(),{code:'rights_changed',status:403});
    await checkpoint('done');
  }finally{client.destroy();process.stdin.destroy();}
}
run().catch(err=>{console.error('fixture failed',err.code||err.name,err.stack?.match(/rebind_maintenance_smoke\.cjs:\d+/)?.[0]);process.exit(1);});
