'use strict';
// Ephemeral test identity travels through an anonymous IPC channel only.
// Each phase runs in a fresh process without an inherited ticket or web session.
const assert = require('node:assert/strict');
const {fork} = require('node:child_process');
const {once} = require('node:events');
const {randomBytes} = require('node:crypto');
const {createInterface} = require('node:readline');
const [modulePath, testOrigin, version, phase] = process.argv.slice(2);
const v2 = version === '2';
assert.match(testOrigin, /^http:\/\/127\.0\.0\.1:\d+$/);
const {DeviceClient, generateIdentity} = require(modulePath);

async function runClient() {
  const [identity] = await once(process, 'message');
  let metadata;
  const client = new DeviceClient(identity, {testOrigin, onMetadata: async m => { metadata = m; }});
  async function checkpoint(stage) {
    const resumed = once(process, 'message');
    process.send({stage});
    await resumed;
  }
  if (phase === 'register') {
    await client.register();
    const fields = ['admin_path','device','expires_at','grant','public_key'];
    if (v2 || 'protocol' in metadata) fields.push('protocol');
    assert.deepEqual(Object.keys(metadata).sort(), fields.sort());
    assert.equal(metadata.protocol ?? 1, Number(version));
    assert.equal(metadata.device, identity.device);
    await assert.rejects(client.call('read'), {code:'device_authorization_pending'});
    const approved = once(process, 'message');
    process.send({stage:'pending', device:metadata.device, grant:metadata.grant});
    await approved;
  } else if (phase === 'restart') {
    const read = await client.call('read');
    assert.equal(read.status, 200);
    const ids = items => items.map(item => item.account_id).sort((a,b) => a-b);
    assert.deepEqual(ids(read.data.accounts), v2 ? [19,20] : [19]);
    if (v2) {
      assert.deepEqual(ids(read.data.catalog), [19,20]);
      await checkpoint('catalog');
      const next = await client.call('read');
      assert.deepEqual(ids(next.data.catalog), [19,20,37,38]);
      assert.deepEqual(ids(next.data.accounts), [19,20,37,38]);
    }
    const first = client.ticket;
    await client.renew();
    assert.ok(first && client.ticket && first !== client.ticket);
    await checkpoint('held');
    const job = randomBytes(16).toString('hex');
    const account = v2 ? 37 : 19;
    const claim = await client.call('claim', {account_id:account, request_id:job, registered_ids:[account]});
    assert.equal(claim.status, 200);
    assert.equal(claim.data.job_id, job);
    await checkpoint('recovered');
    await assert.rejects(client.call('read'), {code:'rights_changed',status:403});
    await assert.rejects(client.call('heartbeat', {job_id:job}), {code:'rights_changed'});
  } else {
    await assert.rejects(client.renew(), {code:'rights_changed',status:403});
  }
  client.destroy();
  process.disconnect();
}

async function orchestrate() {
  const identity = generateIdentity(Number(version));
  const lines = createInterface({input:process.stdin});
  let worker;
  lines.on('line', line => {
    if (line === 'continue' && worker?.connected) worker.send('continue');
  });
  for (const mode of ['register', 'restart', 'after-revoke']) {
    worker = fork(__filename, [modulePath,testOrigin,version,mode], {windowsHide:true, timeout:45000});
    worker.on('message', event => {
      if (event.stage === 'pending') identity.grant = event.grant;
      console.log(JSON.stringify(event));
    });
    worker.send(identity);
    const [code] = await once(worker, 'exit');
    assert.equal(code, 0);
  }
  lines.close();
  console.log(JSON.stringify({stage:'revoked'}));
}

(phase ? runClient() : orchestrate()).catch(error => {
  console.error('Device smoke failed', phase || 'controller', error.code || error.name);
  process.exit(1);
});
