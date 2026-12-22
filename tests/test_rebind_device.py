"""Isolated device-to-hub-to-stub tests. Never read production secrets."""
import base64
import concurrent.futures
import hashlib
import hmac
import http.client
import json
import secrets
import sqlite3
import subprocess
import threading
import time
import unittest
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from unittest import mock

import test_hub as base
import rebind_device as rd

FIX = json.loads((Path(__file__).parent/'fixtures/device-rebind-v1.json').read_bytes())
V2 = json.loads((Path(__file__).parent/'fixtures/device-rebind-v2.json').read_bytes())
ADMIN = '/admin/api/rebind-devices'
POST = '/hub/device/rebind'


def sign(data, version=None):
    js = """const c=require('node:crypto'), f=JSON.parse(require('fs').readFileSync(0,'utf8'));
    const k=c.createPrivateKey({key:Buffer.concat([Buffer.from('302e020100300506032b657004220420','hex'),
      Buffer.from(f.seed,'hex')]),format:'der',type:'pkcs8'});
    process.stdout.write(c.sign(null,Buffer.from('MKT-DEVICE-V'+f.v+'.'+f.payload),k).toString('base64url'))"""
    payload = rd.encode(json.dumps(data,separators=(',',':')).encode())
    signature = subprocess.check_output([str(rd.NODE),'-e',js],executable=str(rd.NODE),input=json.dumps(
        dict(seed=FIX['ed25519_seed_hex'],payload=payload,v=version or data['v'])).encode()).decode()
    return dict(payload=payload,signature=signature)


class DeviceTests(unittest.TestCase):
    def setUp(self):
        self.bridge_key = secrets.token_bytes(32)
        self.calls = []
        calls, key = self.calls, self.bridge_key
        class Pool(BaseHTTPRequestHandler):
            def do_POST(self):
                data = json.loads(self.rfile.read(int(self.headers['Content-Length'])))
                assert self.path == '/api/internal/rebind_worker'
                assert not self.headers.get('Cookie') and not self.headers.get('X-Hub-User')
                version=json.loads(rd.decode(data['payload']))['v']
                assert hmac.compare_digest(data['mac'],hmac.digest(key,(f'MKT-BRIDGE-V{version}.'+data['payload']).encode(),'sha256').hex())
                calls.append(json.loads(rd.decode(data['payload'])))
                self.send_response(200)
                self.send_header('Content-Type','application/json')
                self.end_headers()
                self.wfile.write(b'{"ok":true,"jobs":[]}')
            def log_message(self,*args):pass
        self.pool = ThreadingHTTPServer(('127.0.0.1',0),Pool)
        threading.Thread(target=self.pool.serve_forever,kwargs={'poll_interval':.02},daemon=True).start()
        self.addCleanup(self.pool.server_close)
        self.addCleanup(self.pool.shutdown)
        env = mock.patch.dict('os.environ',MKT_POOL_REBIND_ENABLED='1',MKT_POOL_REBIND_BRIDGE_KEY_HEX=self.bridge_key.hex())
        env.start()
        self.addCleanup(env.stop)
        owner = mock.patch.object(base.core,'OWNER_ADMIN','fictional@example.invalid')
        owner.start()
        self.addCleanup(owner.stop)
        base.ServerTests.setUp(self)
        self.addCleanup(base.ServerTests.tearDown,self)
        self.srv.state.data['admin_split'] = True
        self.app = dict(id=rd.APP,slug=rd.APP,type='python',stage='live',status='listed',owner_slug='example',
                        owner_email=base.core.OWNER_ADMIN,port=self.pool.server_port)
        self.srv.state.data['apps'][rd.APP] = self.app
        self.admin = self.login(base.core.OWNER_ADMIN)
        self.grant = self.ticket = ''

    def login(self,email):
        sid = self.srv.sessions.create(email,'Test',scope='admin')
        return {'Host':self.srv.admin_host,'Origin':self.srv.admin_origin,'Cookie':'hub_asid='+sid,
                'X-CSRF':self.srv.sessions.get(sid,'admin')['csrf']}

    def post(self,data,path=POST,headers=None):
        conn=http.client.HTTPConnection('127.0.0.1',self.srv.server_port,timeout=10)
        try:
            h={'Host':self.srv.main_origin.split('//')[1],'Content-Type':'application/json',**(headers or {})}
            conn.request('POST',path,json.dumps(data).encode(),h)
            response=conn.getresponse()
            self.assertIsNone(response.getheader('Set-Cookie'))
            body=response.read()
            return response.status,json.loads(body) if body.startswith(b'{') else {}
        finally:conn.close()

    def msg(self,op='read',args=None,**over):
        body=dict(rd.SCOPE,operation=op,input=args or {},ts=int(time.time()),nonce=rd.encode(secrets.token_bytes(16)),
                  device=FIX['device'],grant=self.grant,ticket=self.ticket if op not in ('register','renew') else '')
        body.update(over)
        return sign(body)

    def register(self):
        code,r=self.post(self.msg('register',{'public_key':FIX['public_key']}))
        self.assertEqual(code,200,r)
        self.grant=r['grant']
        self.decision=dict(grant=self.grant,device=FIX['device'],action='approve')

    def v2(self, op='read', args=None, prefix=2, **over):
        data=json.loads(rd.decode(V2['requests']['read']['payload']))
        data.update(operation=op,input=args or {},ts=int(time.time()),nonce=rd.encode(secrets.token_bytes(16)),
                    grant='' if op=='register' else self.grant,ticket='' if op in ('register','renew') else self.ticket)
        data.update(over)
        return sign(data,prefix)

    def register_v2(self):
        code,result=self.post(self.v2('register',{'public_key':V2['public_key']}))
        self.assertEqual(code,200)
        self.grant=result['grant']
        self.decision=dict(action='approve',grant=self.grant,device=V2['device'],
                           protocol=2,account_scope='eligible_guangdada')

    def maintenance(self, op='read', data=None):
        return self.v2(op, data, scope='pool.rebind.maintenance', grant=getattr(self,'round_id',self.grant))

    def renew_maintenance(self):
        status, reply = self.post(self.v2('renew'))
        self.assertEqual(status, 200)
        self.assertIs(reply['maintenance_enabled'], True)
        self.ticket = reply['ticket']
        self.round_id = reply['maintenance_grant']
        self.assertNotEqual(self.round_id, self.grant)

    def set_maintenance(self, enabled, headers=None, **fields):
        data = dict(self.decision, action='enable_maintenance' if enabled else 'disable_maintenance')
        return self.post({**data, **fields}, ADMIN, headers or self.admin)

    def approve_v2(self):
        self.register_v2()
        self.assertEqual(self.post(self.decision, ADMIN, self.admin)[0], 200)
        reply = self.post(self.v2('renew'))[1]
        self.assertNotIn('maintenance_enabled', reply)
        self.assertNotIn('maintenance_grant', reply)
        self.ticket = reply['ticket']

    def test_maintenance_old_round_after_reapproval(self):
        self.approve_v2()
        self.assertEqual(self.set_maintenance(True)[0], 200)
        first = self.post(self.v2('renew'))[1]
        self.ticket = first['ticket']
        old = first.get('maintenance_grant', self.grant)  # previous client used the main grant
        def operation(grant, op='read', args=None, **kwargs):
            return self.post(self.v2(op, args, scope=rd.MAINTENANCE, grant=grant, **kwargs))
        claim = dict(account_id=19, registered_ids=[19,20], request_id='b'*32)
        self.assertEqual(operation(old, 'claim', claim)[0], 200)
        self.assertEqual(self.set_maintenance(False)[0], 200)
        self.assertEqual(self.set_maintenance(True)[0], 200)
        disabled = (403, {'ok':False, 'error':'maintenance_disabled'})
        self.assertEqual(operation(old, 'heartbeat', dict(job_id='b'*32)), disabled)
        self.assertEqual(self.post(self.v2())[0], 200)
        second = self.post(self.v2('renew'))[1]
        self.ticket = second['ticket']
        current = second['maintenance_grant']
        self.assertRegex(current, r'^[0-9a-f]{32}$')
        self.assertEqual(len({self.grant, old, current}), 3)
        self.assertEqual(operation(self.grant), disabled)
        self.assertEqual(operation(old), disabled)
        self.assertEqual(operation(old, 'claim', claim), disabled)
        self.assertEqual(operation(old, 'save', dict(job_id='b'*32,identity='test@example.invalid',
                                                     bundle={'cookies':[{}]})), disabled)
        self.assertEqual(operation(current, ticket=first['ticket'])[0], 401)
        self.assertEqual(self.post(self.v2(grant=current))[0], 403)
        self.assertEqual(self.post(self.v2('renew',grant=current))[0], 403)
        self.assertNotEqual(self.set_maintenance(False,grant=current)[0], 200)
        self.assertEqual(operation(current)[0], 200)
        self.assertEqual(self.post(self.v2('renew'))[1]['maintenance_grant'], current)
        self.assertEqual([x['grant'] for x in self.calls], [old,self.grant,current])

    def test_maintenance_default_signed_scope_and_independent_revoke(self):
        self.approve_v2()
        disabled = (403, {'ok':False, 'error':'maintenance_disabled'})
        self.assertEqual(self.post(self.maintenance()), disabled)
        self.assertEqual(self.set_maintenance(True)[0], 200)
        self.assertEqual(self.post(self.maintenance()), disabled)
        self.renew_maintenance()
        self.assertEqual(self.post(self.maintenance())[0], 200)
        self.assertEqual(self.calls[-1]['scope'], 'pool.rebind.maintenance')
        self.assertEqual(self.post(self.v2())[0], 200)
        self.assertEqual(self.calls[-1]['scope'], 'pool.rebind.recovery')
        self.assertEqual(self.post(self.v2('register', {'public_key':V2['public_key']}))[0], 200)
        reply = self.post(self.v2('renew'))[1]
        self.assertIs(reply['maintenance_enabled'], True)
        self.ticket = reply['ticket']
        self.assertEqual(self.set_maintenance(False)[0], 200)
        self.assertEqual(self.post(self.maintenance()), disabled)
        self.assertEqual(self.post(self.v2())[0], 200)
        self.assertNotIn('maintenance_enabled', self.post(self.v2('renew'))[1])
        self.assertEqual(len(self.calls), 3)

    def test_maintenance_only_approved_v2_and_exact_owner(self):
        self.srv.state.data['admin_split'] = False
        with mock.patch.dict('os.environ', MKT_POOL_REBIND_ADMIN_ONLY='1'):
            self.register_v2()
            self.assertNotEqual(self.set_maintenance(True)[0], 200)
            self.assertEqual(self.post(self.decision, ADMIN, self.admin)[0], 200)
            for bad in [dict(grant='f'*32), dict(device='a'*64), dict(protocol=1),
                        dict(account_scope='all'), dict(unknown=True)]:
                self.assertNotEqual(self.set_maintenance(True, **bad)[0], 200)
            for headers in [self.login('boss@bolegames.com'), {**self.admin, 'X-CSRF':'wrong'},
                            dict(self.admin, Origin=self.srv.main_origin),
                            dict(self.admin, Host=self.srv.main_origin.split('//')[1], Origin=self.srv.main_origin)]:
                self.assertEqual(self.set_maintenance(True, headers)[0], 403)
            with mock.patch.object(base.hubd.Handler, 'access', return_value='view'):
                self.assertEqual(self.set_maintenance(True)[0], 403)
            self.assertEqual(self.set_maintenance(True)[0], 200)
            self.assertIs(self.post({'action':'list'}, ADMIN, self.admin)[1]['devices'][0]['maintenance_enabled'], True)
            self.renew_maintenance()
            with mock.patch.dict(self.app, owner_email='other@example.invalid'):
                self.assertEqual(self.post(self.maintenance())[0], 403)
                self.assertEqual(self.post(self.v2('renew'))[0], 403)
            with mock.patch.dict('os.environ', MKT_POOL_REBIND_ENABLED='0'):
                self.assertEqual(self.set_maintenance(False)[0], 200)
                self.assertEqual(self.set_maintenance(True)[0], 503)
            self.assertEqual(self.post(self.maintenance())[1]['error'], 'maintenance_disabled')
            self.assertEqual(self.set_maintenance(True)[0], 200)
            self.assertEqual(self.post(dict(self.decision, action='revoke'), ADMIN, self.admin)[0], 200)
            self.assertEqual(self.post(self.maintenance())[1]['error'], 'revoked')
            self.assertEqual(self.post(self.v2('renew'))[1]['error'], 'revoked')
            self.assertNotEqual(self.set_maintenance(True)[0], 200)
            self.assertFalse(self.calls)

    def test_maintenance_withdraw_after_signature_before_dispatch(self):
        self.approve_v2()
        self.assertEqual(self.set_maintenance(True)[0], 200)
        self.renew_maintenance()
        verified, release = threading.Event(), threading.Event()
        original = rd.signed_message

        def pause(*args):
            result = original(*args)
            verified.set()
            if not release.wait(10):
                raise AssertionError("release waiting device request")
            return result

        req = self.maintenance()
        with mock.patch.object(rd, "signed_message", pause), concurrent.futures.ThreadPoolExecutor(1) as executor:
            pending = executor.submit(self.post, req)
            try:
                self.assertTrue(verified.wait(10))
                self.assertEqual(self.set_maintenance(False)[0], 200)
                self.assertEqual(self.set_maintenance(True)[0], 200)
            finally:
                release.set()
            self.assertEqual(pending.result(timeout=10), (403, {"ok":False, "error":"maintenance_disabled"}))
        self.assertFalse(self.calls)
        self.assertEqual(self.post(self.v2())[0], 200)

    def test_maintenance_bounds_and_six_operations(self):
        self.approve_v2()
        self.assertEqual(self.set_maintenance(True)[0], 200)
        self.renew_maintenance()
        job = 'b'*32
        data = dict(account_id=37, request_id=job)
        for extra in [{}, dict(registered_ids=[37], retry=True), dict(registered_ids=[37,37]),
                      dict(registered_ids=[19]), dict(registered_ids=[37,False]),
                      dict(registered_ids=list(range(1,502)))]:
            self.assertEqual(self.post(self.maintenance('claim', {**data, **extra}))[0], 400)
        for op, args in [('register',dict(public_key=V2['public_key'])),('renew',{}),('login',{})]:
            self.assertNotEqual(self.post(self.maintenance(op,args))[0], 200)
        normal = self.v2()
        raw = json.loads(rd.decode(normal['payload']))
        raw['scope'] = 'pool.rebind.maintenance'
        self.assertEqual(self.post(dict(normal, payload=rd.encode(rd.packed(raw))))[0], 403)
        self.assertFalse(self.calls)
        claim = dict(data, registered_ids=list(range(1,501)), retry=False)
        for op, args in [('read',{}), ('claim',claim), ('heartbeat',dict(job_id=job)),
                         ('save',dict(job_id=job,identity='fixture@example.invalid',bundle={'cookies':[{}]})),
                         ('fail',dict(job_id=job,reason='login_rejected')), ('cancel',dict(job_id=job))]:
            req = self.maintenance(op,args)
            self.assertEqual(self.post(req)[0], 200)
            self.assertEqual(self.post(req)[0], 409)
            self.assertEqual((self.calls[-1]['scope'],self.calls[-1]['operation']), ('pool.rebind.maintenance',op))
        self.assertEqual(len(self.calls), 6)

    def test_maintenance_old_grant_stays_recovery_only(self):
        self.approve_v2()
        path = self.srv.state_dir/'rebind-device.sqlite3'
        with sqlite3.connect(path) as db:
            db.execute("DROP TABLE IF EXISTS maintenance_rounds")
            db.execute("CREATE TABLE maintenance_grants(grant_id TEXT PRIMARY KEY, device TEXT, owner TEXT)")
            db.execute("INSERT INTO maintenance_grants SELECT id,device,owner FROM grants_v2")
        db.close()
        self.assertEqual(self.post(self.v2())[0], 200)
        self.assertEqual(self.post(self.maintenance())[1]['error'], 'maintenance_disabled')
        self.assertEqual(self.set_maintenance(True)[0], 200)
        self.assertEqual(self.set_maintenance(True)[0], 409)
        self.renew_maintenance()
        self.assertEqual(self.post(self.maintenance())[0], 200)
        self.assertEqual(self.post(dict(self.decision,action='revoke'), ADMIN, self.admin)[0], 200)
        with sqlite3.connect(path) as db:
            self.assertEqual(db.execute('SELECT count(*) FROM maintenance_rounds').fetchone()[0], 0)
            self.assertEqual(db.execute("SELECT count(*) FROM audit WHERE op='maintenance.read' AND outcome='dispatch'").fetchone()[0], 1)
        db.close()

    def test_maintenance_v1_unchanged(self):
        self.authorize()
        self.assertNotEqual(self.set_maintenance(True)[0], 200)
        self.assertNotEqual(self.post(self.msg(scope='pool.rebind.maintenance'))[0], 200)
        self.assertNotIn('maintenance_enabled', self.post(self.msg('renew'))[1])
        self.assertFalse(self.calls)

    def test_v2_vectors_and_domain_separation(self):
        for req in V2['requests'].values():
            self.assertTrue(rd.verify(V2['public_key'],req['payload'],req['signature'],2))
            self.assertFalse(rd.verify(V2['public_key'],req['payload'],req['signature'],1))
        proof=json.loads(rd.decode(V2['bridge']['payload']))
        self.assertEqual(rd.bridge_envelope(proof,bytes.fromhex(V2['bridge_key_hex'])),V2['bridge'])

    def test_v2_cannot_reuse_old_approval_or_key(self):
        self.authorize()
        for request in [self.v2('register',{'public_key':V2['public_key']}),self.v2('renew'),self.v2()]:
            self.assertNotEqual(self.post(request)[0],200)
        self.assertEqual(self.post(self.msg())[0],200)
        self.assertEqual(self.calls[0]['account_ids'],[19])
        self.assertEqual(self.post(dict(self.decision,action='revoke'),ADMIN,self.admin)[0],200)
        self.assertNotEqual(self.post(self.v2('register',{'public_key':V2['public_key']}))[0],200)

    def test_v2_cannot_displace_existing_legacy_grant(self):
        # A database created by the original single-account release.
        legacy = dict(action='revoke',grant='e'*32,device='d'*64)
        path = self.srv.state_dir/'rebind-device.sqlite3'
        with sqlite3.connect(path) as db:
            db.execute("""CREATE TABLE grants(
                id TEXT PRIMARY KEY, device TEXT UNIQUE, pub TEXT, status TEXT,
                owner TEXT, created INTEGER, expires INTEGER, ticket_hash TEXT, ticket_exp INTEGER)""")
            db.execute("INSERT INTO grants VALUES (?,?,?,'approved',?,1,0,NULL,0)",
                       (legacy['grant'],legacy['device'],'unused',base.core.OWNER_ADMIN))
        db.close()
        self.register_v2()
        self.assertEqual(self.post(self.decision,ADMIN,self.admin)[0],409)
        self.assertEqual(self.post(self.v2('renew'))[1]['error'],'pending')
        self.assertEqual(self.post(legacy,ADMIN,self.admin)[0],200)
        self.assertEqual(self.post(self.decision,ADMIN,self.admin)[0],200)
        self.assertEqual(self.post(self.v2('renew'))[0],200)
        with sqlite3.connect(path) as db:
            self.assertEqual(db.execute("SELECT device,status FROM grants").fetchall(),[(legacy['device'],'revoked')])
            self.assertEqual(db.execute("SELECT protocol,account_scope,status FROM grants_v2").fetchall(),
                             [(2,'eligible_guangdada','approved')])
        db.close()

    def test_v2_explicit_scope_and_revoke(self):
        self.register_v2()
        listing=self.post({'action':'list'},ADMIN,self.admin)[1]['devices']
        self.assertEqual((listing[0]['protocol'],listing[0]['account_scope']),(2,'eligible_guangdada'))
        old=dict(action='approve',device=V2['device'],grant=self.grant)
        for bad in [old,dict(self.decision,protocol=1),dict(self.decision,account_scope='all')]:
            self.assertNotEqual(self.post(bad,ADMIN,self.admin)[0],200)
        self.assertEqual(self.post(self.v2('renew'))[1]['error'],'pending')
        self.assertEqual(self.post(self.decision,ADMIN,self.admin)[0],200)
        self.ticket=self.post(self.v2('renew'))[1]['ticket']
        for bad in [self.msg(),self.msg('renew'),self.v2(prefix=1),self.v2(account_ids=[19]),
                    self.v2(account_scope='all'),self.v2(v=2.0),self.v2(scope='maintenance')]:
            self.assertNotEqual(self.post(bad)[0],200)
        self.assertFalse(self.calls)
        self.assertEqual(self.post(self.v2())[0],200)
        self.assertEqual(self.calls[-1]['account_scope'],'eligible_guangdada')
        self.assertNotIn('account_ids',self.calls[-1])
        self.assertEqual(self.post(dict(self.decision,action='revoke'),ADMIN,self.admin)[0],200)
        for op in ['read','renew']:
            self.assertEqual(self.post(self.v2(op))[0],403)
        self.assertEqual(len(self.calls),1)

    def test_v2_claim_registered_ids_are_hints_only(self):
        self.register_v2()
        self.assertEqual(self.post(self.decision,ADMIN,self.admin)[0],200)
        self.ticket=self.post(self.v2('renew'))[1]['ticket']
        args=dict(account_id=37,request_id='c'*32,registered_ids=[19,37])
        for bad in [0,-1,True,1.0,2**53,'37']:
            self.assertEqual(self.post(self.v2('claim',dict(args,account_id=bad,registered_ids=[bad])))[0],400)
        for ids in [[],[19],[37,37],[True,37],[37,{}],list(range(1,502)),None]:
            self.assertEqual(self.post(self.v2('claim',dict(args,registered_ids=ids)))[0],400)
        self.assertFalse(self.calls)
        self.assertEqual(self.post(self.v2('claim',args))[0],200)
        self.assertEqual(self.calls[-1]['input'],args)

    def test_v2_pending_refresh_does_not_restore_revoked_device(self):
        self.register_v2()
        previous = self.decision
        path = self.srv.state_dir/'rebind-device.sqlite3'
        with sqlite3.connect(path) as db:
            db.execute("UPDATE grants_v2 SET expires=1")
        db.close()
        self.assertEqual(self.post(previous,ADMIN,self.admin)[0],409)
        self.register_v2()
        self.assertNotEqual(previous['grant'], self.grant)
        self.assertEqual(self.post(previous,ADMIN,self.admin)[0],409)
        self.assertEqual(self.post(self.v2('renew'))[1]['error'],'pending')
        self.assertEqual(self.post(dict(self.decision,action='revoke'),ADMIN,self.admin)[0],200)
        self.assertEqual(self.post(self.v2('register',{'public_key':V2['public_key']}))[1]['error'],'revoked')

    def test_v2_expiry_during_permission_check(self):
        self.register_v2()
        self.assertEqual(self.post(self.decision,ADMIN,self.admin)[0],200)
        self.ticket=self.post(self.v2('renew'))[1]['ticket']
        check=rd.target
        def slow_target(*args):
            result=check(*args)
            clock.time.return_value=time.time()+65
            return result
        for operation in ['renew','read']:
            req=self.v2(operation)
            with mock.patch.object(rd,'time',wraps=time) as clock, mock.patch.object(rd,'target',slow_target):
                self.assertEqual(self.post(req)[0],401)
        self.assertFalse(self.calls)

    def authorize(self):
        self.register()
        self.assertEqual(self.post(self.decision,ADMIN,self.admin)[0],200)
        code,r=self.post(self.msg('renew'))
        self.assertEqual(code,200,r)
        self.ticket=r['ticket']

    def test_vectors(self):
        for req in FIX['requests'].values():
            self.assertTrue(rd.verify(FIX['public_key'],req['payload'],req['signature']))
            self.assertFalse(rd.verify(FIX['public_key'],req['payload']+'x',req['signature']))
        outer=FIX['bridge']
        p=json.loads(rd.decode(outer['payload']))
        self.assertEqual(rd.bridge_envelope(p,bytes.fromhex(FIX['bridge_key_hex'])),outer)

    def test_unsplit_owner_approval_and_revocation(self):
        self.srv.state.data['admin_split'] = False
        self.app.update(name="模拟账号池", desc="测试", group="测试", owner_name="测试", owner_slug="test")
        sid = self.srv.sessions.create(base.core.OWNER_ADMIN, 'Owner', scope='main')
        main = {'Host': self.srv.main_origin.split('//')[1], 'Origin': self.srv.main_origin,
                'Cookie': 'hub_sid='+sid, 'X-CSRF': self.srv.sessions.get(sid, 'main')['csrf']}

        def visible(identity):
            status, _, raw = base.ServerTests.req(self, '/admin/api/state', headers=identity)
            self.assertEqual(status, 200)
            return json.loads(raw)['can_manage_rebind']

        with mock.patch.dict('os.environ', MKT_POOL_REBIND_ADMIN_ONLY='1'):
            self.register_v2()
            self.assertTrue(visible(self.admin))
            self.assertFalse(visible(main))
            self.assertEqual(base.ServerTests.req(self, '/admin/', headers=main)[0], 200)
            for bad in (main, dict(self.admin, Host=main['Host'], Origin=main['Origin']),
                        dict(self.admin, Cookie='hub_asid='+sid), dict(self.admin, Cookie=main['Cookie']),
                        dict(self.admin, Origin=main['Origin']), {**self.admin, 'X-CSRF': 'wrong'},
                        self.login('boss@bolegames.com')):
                self.assertEqual(self.post(self.decision, ADMIN, bad)[0], 403)
            self.assertEqual(self.post(self.v2('renew'))[1]['error'], 'pending')
            self.assertEqual(self.post(self.decision, ADMIN, self.admin)[0], 200)
            self.ticket = self.post(self.v2('renew'))[1]['ticket']
            self.assertEqual(self.post(self.v2())[0], 200)
            with mock.patch.dict('os.environ', MKT_POOL_REBIND_ADMIN_ONLY='0'):
                self.assertNotEqual(self.post(self.v2('renew'))[0], 200)
                self.assertNotEqual(self.post(self.v2())[0], 200)
                self.assertFalse(self.post({'action':'list'}, ADMIN, self.admin)[1]['enabled'])
            with mock.patch.dict('os.environ', MKT_POOL_REBIND_ENABLED='0', MKT_POOL_REBIND_ADMIN_ONLY='0'):
                self.assertTrue(visible(self.admin))
                self.assertFalse(visible(main))
                self.assertEqual(self.post(self.decision, ADMIN, self.admin)[0], 503)
                revoke = dict(self.decision, action='revoke')
                self.assertEqual(self.post(revoke, ADMIN, main)[0], 403)
                self.assertEqual(self.post(revoke, ADMIN, self.admin)[0], 200)
            self.assertEqual(self.post(self.v2('renew'))[0], 403)
            self.assertEqual(self.post(self.v2())[0], 403)
            self.assertEqual(len(self.calls), 1)
            self.assertFalse(self.srv.state.data['admin_split'])

    def test_unsplit_requires_explicit_opt_in_and_https(self):
        self.srv.state.data['admin_split'] = False
        for value in ('', '0', 'true', '1 '):
            with mock.patch.dict('os.environ', MKT_POOL_REBIND_ADMIN_ONLY=value):
                self.assertFalse(rd.management_available(self.srv))
                self.assertNotEqual(self.post(self.v2('register', {'public_key':V2['public_key']}))[0], 200)
        with mock.patch.dict('os.environ', MKT_POOL_REBIND_ADMIN_ONLY='1'):
            for origin in ('http://'+self.srv.admin_host, self.srv.main_origin):
                with mock.patch.object(self.srv, 'admin_origin', origin):
                    self.assertFalse(rd.management_available(self.srv))
                    self.assertNotEqual(self.post(self.v2('register', {'public_key':V2['public_key']}))[0], 200)
        self.assertFalse(self.calls)

    def test_disabled_admin_ui_and_role(self):
        self.app.update(name="模拟账号池", desc="测试", group="测试", owner_name="测试", owner_slug="test")
        for identity, expected in [(self.admin,True),(self.login('boss@bolegames.com'),False)]:
            s,_,raw=base.ServerTests.req(self,'/admin/api/state',headers=identity)
            self.assertEqual(s,200)
            self.assertEqual(json.loads(raw).get('can_manage_rebind',False),expected)
        with mock.patch.dict('os.environ',MKT_POOL_REBIND_ENABLED='0'):
            self.assertFalse(json.loads(base.ServerTests.req(self,'/admin/api/state',headers=self.admin)[2]).get('can_manage_rebind'))
            self.assertEqual(self.post({'action':'list'},ADMIN,self.admin)[0],503)

    def test_disabled_or_missing_key_still_allows_revocation(self):
        self.authorize()
        for options in [dict(MKT_POOL_REBIND_ENABLED='0'),dict(MKT_POOL_REBIND_BRIDGE_KEY_HEX='')]:
            with mock.patch.dict('os.environ',**options):
                self.assertTrue(rd.management_available(self.srv))
                self.assertEqual(self.post({'action':'list'},ADMIN,self.admin)[0],200)
                self.assertEqual(self.post(self.decision,ADMIN,self.admin)[0],503)
                self.assertEqual(self.post(self.msg('renew'))[0],503)
        with mock.patch.dict('os.environ',MKT_POOL_REBIND_ENABLED='0'):
            self.assertEqual(self.post(dict(self.decision,action='revoke'),ADMIN,self.admin)[0],200)
        self.assertEqual(self.post(self.msg('renew'))[0],403)
        self.assertFalse(self.calls)

    def test_approval_requires_current_owner_and_edit_access(self):
        self.register()
        with mock.patch.dict(self.app,owner_email='other@example.invalid'):
            self.assertEqual(self.post(self.decision,ADMIN,self.admin)[0],403)
        with mock.patch.object(base.hubd.Handler,'access',return_value='view'):
            self.assertEqual(self.post(self.decision,ADMIN,self.admin)[0],403)
        self.assertEqual(self.post(self.msg('renew'))[1]['error'],'pending')

    def test_approval_expiry_ticket_expiry_and_tamper(self):
        self.register()
        db_path=self.srv.state_dir/'rebind-device.sqlite3'
        with sqlite3.connect(db_path) as db:
            db.execute("UPDATE grants SET expires=1")
        db.close()
        self.assertEqual(self.post(self.decision,ADMIN,self.admin)[0],409)
        self.grant=''
        self.authorize()
        req=self.msg()
        obj=json.loads(rd.decode(req['payload']))
        obj['nonce']=rd.encode(secrets.token_bytes(16))
        self.assertEqual(self.post(dict(req,payload=rd.encode(rd.packed(obj))))[0],403)
        with sqlite3.connect(db_path) as db:
            db.execute("UPDATE grants SET ticket_exp=1")
        db.close()
        self.assertEqual(self.post(req)[0],401)
        self.assertEqual(self.post(self.msg('renew'))[0],200)
        self.assertFalse(self.calls)

    def test_restart_replay_and_all_operations(self):
        self.authorize()
        original=self.msg()
        self.assertEqual(self.post(original)[0],200)
        path=self.srv.state_dir
        old=self.srv
        old.state.save()
        newer=base.hubd.Server(('127.0.0.1',0),path,base.FakeBole(),dry=True)
        self.srv=newer
        old.shutdown()
        old.server_close()
        old.activity.db.close()
        threading.Thread(target=newer.serve_forever,kwargs={'poll_interval':.02},daemon=True).start()
        self.assertEqual(self.post(original)[0],409)
        self.ticket=self.post(self.msg('renew'))[1]['ticket']
        for op,extra in [('heartbeat',dict(verification=True)),('fail',dict(reason='identity_mismatch')),
                         ('save',dict(identity='example.invalid',bundle={'cookies':[{}]})),('cancel',{})]:
            self.assertEqual(self.post(self.msg(op,dict(job_id='a'*32,**extra)))[0],200)
        self.assertEqual([c['operation'] for c in self.calls],['read','heartbeat','fail','save','cancel'])

    def test_bridge_failure_no_implicit_retry(self):
        self.authorize()
        req=self.msg()
        with mock.patch.object(rd,'forward',side_effect=rd.Denied(503,'unavailable')) as relay:
            self.assertEqual(self.post(req)[0],503)
            self.assertEqual(self.post(req)[0],409)
            relay.assert_called_once()

    def test_audit_and_malformed(self):
        for raw in [b'{"op":1,"op":2}', b'{"op":NaN}', b'{"op":1e900}', b'[]']:
            with self.assertRaises((rd.Denied,ValueError)):
                rd.parse(raw)
        self.authorize()
        self.assertEqual(self.post(self.msg())[0],200)
        self.assertEqual(self.post(dict(self.decision,action='revoke'),ADMIN,self.admin)[0],200)
        with sqlite3.connect(self.srv.state_dir/'rebind-device.sqlite3') as db:
            self.assertEqual([r[0] for r in db.execute("SELECT op FROM audit ORDER BY rowid")],
                             ['register','approve','renew','read','read','revoke'])
        db.close()

    def test_one_time_approval_renew_and_revoke(self):
        self.register()
        self.assertEqual(self.post(self.msg('renew')),(403,dict(ok=False,error='pending')))
        self.assertEqual(self.post(self.decision,ADMIN,self.admin)[0],200)
        self.assertEqual(self.post(self.decision,ADMIN,self.admin)[0],409)
        self.srv.sessions.drop_email(base.core.OWNER_ADMIN)
        self.assertIn(self.post(self.decision,ADMIN,self.admin)[0],(401,403))
        self.ticket=self.post(self.msg('renew'))[1]['ticket']
        old=self.ticket
        self.ticket=self.post(self.msg('renew'))[1]['ticket']
        self.assertEqual(self.post(self.msg(ticket=old))[0],401)
        req=self.msg()
        self.assertEqual(self.post(req)[0],200)
        self.assertEqual(self.post(req)[0],409)
        self.assertEqual(len(self.calls),1)
        wire=self.calls[0]
        self.assertEqual(wire['request_sha256'],hashlib.sha256(rd.decode(req['payload'])).hexdigest())
        self.assertEqual(wire['owner'],base.core.OWNER_ADMIN)
        self.assertEqual(wire['operation'],'read')
        self.assertNotIn('ticket',wire)
        admin=self.login(base.core.OWNER_ADMIN)
        self.assertEqual(self.post(dict(self.decision,action='revoke'),ADMIN,admin)[0],200)
        for op in ['read','renew','cancel']:
            self.assertEqual(self.post(self.msg(op,{'job_id':'a'*32} if op=='cancel' else {}))[0],403)
        self.assertEqual(len(self.calls),1)
        raw=(self.srv.state_dir/'rebind-device.sqlite3').read_bytes()
        for value in [old,self.ticket,self.bridge_key.hex(),req['signature']]:
            self.assertNotIn(value.encode(),raw)

    def test_admin_origin_csrf_and_fingerprint(self):
        self.register()
        for h in [self.login('boss@bolegames.com'),dict(self.admin,Origin=self.srv.main_origin),
                  {**self.admin,'X-CSRF':'bad'},dict(self.admin,Host=self.srv.main_origin.split('//')[1])]:
            self.assertNotEqual(self.post(self.decision,ADMIN,h)[0],200)
        self.assertNotEqual(self.post(dict(self.decision,device='f'*64),ADMIN,self.admin)[0],200)
        self.assertEqual(self.post(self.msg('renew'))[0],403)
        code,r=self.post({'action':'list'},ADMIN,self.admin)
        self.assertEqual(code,200)
        self.assertEqual(r['devices'][0]['device'],FIX['device'])

    def test_fail_closed(self):
        self.authorize()
        for key,value in [('stage','lab'),('status','unlisted'),('type','relay'),('owner_email','other@example.invalid')]:
            with mock.patch.dict(self.app,{key:value}):
                self.assertNotEqual(self.post(self.msg())[0],200)
        with mock.patch.object(self.srv.state,'is_admin',return_value=False):
            self.assertEqual(self.post(self.msg('renew'))[0],403)
        with mock.patch.dict('os.environ',MKT_POOL_REBIND_ENABLED='0'):
            self.assertNotEqual(self.post(self.msg())[0],200)
        with mock.patch.object(self.srv,'dry',False):
            self.assertNotEqual(self.post(self.msg())[0],200)
        self.assertFalse(self.calls)

    def test_wrong_scope_and_input(self):
        self.authorize()
        for delta in [dict(hub_stage='lab'),dict(pool_env='live'),dict(account_ids=[20]),dict(account_ids=[19.0]),
                      dict(scope='admin'),dict(app='other'),dict(device='a'*64),dict(ts=int(time.time())-90),
                      dict(operation='deploy'),dict(input=dict(account_id=20)),dict(owner='other')]:
            self.assertNotEqual(self.post(self.msg(**delta))[0],200,delta)
        for args in [dict(account_id=20),dict(account_id=19,registered_ids=[18,19]),dict(account_id=19,action='cancel')]:
            self.assertNotEqual(self.post(self.msg('claim',dict(request_id='b'*32,**args)))[0],200)
        self.assertFalse(self.calls)

    def test_concurrent_replay_and_headers(self):
        self.authorize()
        req=self.msg('claim',dict(account_id=19,request_id='b'*32))
        for headers in [{'Cookie':'other=x'},{'Authorization':'Bearer invalid'},{'Origin':'https://example.invalid'},
                        {'X-Hub-User':'other@example.invalid'}]:
            self.assertNotEqual(self.post(req,headers=headers)[0],200)
        with concurrent.futures.ThreadPoolExecutor(2) as pool:
            self.assertEqual(sorted(pool.map(lambda _:self.post(req)[0],range(2))),[200,409])
        self.assertEqual(len(self.calls),1)
