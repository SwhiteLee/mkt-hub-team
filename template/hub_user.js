// 中枢给的“谁在用”——Node 应用用：const { currentUser, userDir, verifyRelay } = require('./hub_user.js')
//
//   const u = currentUser(req.headers)   // { email, name, role, owner }；没登录返回 null
//   const folder = userDir(u.email)      // 这个人自己的数据文件夹（已经建好），每人一份
//   if (u.role === 'admin' || u.owner) { ... }   // 管理员或作者才能看的功能
//
// 中转应用（程序在发布者电脑上）先验证请求确实是中枢转来的：
//   if (!verifyRelay(req.method, req.url, req.headers, bodyBuffer, process.env.MKT_RELAY_KEY)) 拒绝
const crypto = require('crypto');
const fs = require('fs');
const path = require('path');

const EMAIL = /^[a-z0-9._%+-]{1,64}@[a-z0-9-]{1,63}(\.[a-z0-9-]{1,63})+$/;
const seen = new Map();
const h = (headers, name) => headers[name.toLowerCase()] || '';

function currentUser(headers) {
  let email = String(h(headers, 'X-Hub-User')).trim().toLowerCase();
  if (!EMAIL.test(email)) {
    if (!process.env.HUB_TEST_USER) return null;   // 本机测试时可以设一个假邮箱
    email = process.env.HUB_TEST_USER.toLowerCase();
  }
  return { email, name: decodeURIComponent(h(headers, 'X-Hub-Name')) || email.split('@')[0],
           role: h(headers, 'X-Hub-Role') || 'visitor', owner: h(headers, 'X-Hub-Owner') === '1',
           canEdit: h(headers, 'X-Hub-Access') !== 'view' };   // false = 管理员把他设成了“只读”
}

function userDir(email, base = process.env.APP_DATA_DIR || './data') {
  const dir = path.join(base, 'users', email.toLowerCase().replace(/[^a-z0-9@._-]/g, '_'));
  fs.mkdirSync(dir, { recursive: true });
  return dir;
}

function sharedDir(base = process.env.APP_DATA_DIR || './data') {
  const dir = path.join(base, 'shared');
  fs.mkdirSync(dir, { recursive: true });
  return dir;
}

// 公司 Share 素材库（只读）。app.json 的 "shares" 里申请、管理员批准后才有；没批准返回 null。
// NAS 断线时读文件可能要十来秒才报错，要 try/catch；不要往里写。
function shareDir(sid) {
  const p = process.env['HUB_SHARE_' + String(sid).toUpperCase().replace(/[^A-Z0-9]/g, '_')];
  try { return p && fs.statSync(p).isDirectory() ? p : null; } catch (e) { return null; }
}

// 公司通讯录名单（只读，要管理员批准）。app.json 的 "directory" 里申请，比如 ["bj-overseas"]。
//   const people = directory('bj-overseas')   // [{ name, email, dept, title }]；没批准返回 null
// 名单每 3 小时自动更新、离职的人自动去掉；每次用时现读，别长期缓存。
// 本机测试（设了 HUB_TEST_USER）时返回 3 个示例假人，方便先把页面做出来。
const SAMPLE_PEOPLE = [
  { name: '示例 张三', email: 'zhangsan@example.com', dept: '海外市场 / 投放组', title: '投放专员' },
  { name: '示例 李四', email: 'lisi@example.com', dept: '海外市场 / 设计组', title: '设计师' },
  { name: '示例 王五', email: 'wangwu@example.com', dept: '成都分公司 / 海外市场', title: '市场经理' },
];
function directory(name) {
  if (!/^[a-z0-9-]{2,32}$/.test(String(name))) return null;
  const file = path.join(process.env.HUB_DIRECTORY_DIR || '/hub-directory', name + '.json');
  try { return JSON.parse(fs.readFileSync(file, 'utf8')); }
  catch (e) { return process.env.HUB_TEST_USER ? SAMPLE_PEOPLE.map(p => ({ ...p })) : null; }
}

// 按人限制（应用自己做）：if (!allowed(currentUser(req.headers), ['a@bolegames.com'])) 返回 403
// 注意：生产环境不要设 HUB_TEST_USER。
function allowed(user, emails) {
  return !!user && emails.map(e => String(e).trim().toLowerCase()).includes(user.email);
}

function verifyRelay(method, url, headers, body, key, maxAge = 90) {
  const stamp = parseInt(h(headers, 'X-Hub-Time'), 10);
  const nonce = h(headers, 'X-Hub-Nonce'), sig = h(headers, 'X-Hub-Signature');
  if (!stamp || Math.abs(Date.now() / 1000 - stamp) > maxAge || !nonce || seen.has(nonce)) return false;
  const user = String(h(headers, 'X-Hub-User')).trim().toLowerCase();
  const msg = [method, url, user, String(stamp), nonce, crypto.createHash('sha256').update(body || Buffer.alloc(0)).digest('hex')].join('\n');
  const good = crypto.createHmac('sha256', key).update(msg).digest('hex');
  if (good.length !== String(sig).length || !crypto.timingSafeEqual(Buffer.from(good), Buffer.from(String(sig)))) return false;
  const now = Date.now() / 1000;
  for (const [k, t] of seen) if (now - t > maxAge * 2) seen.delete(k);
  seen.set(nonce, now);
  return true;
}

module.exports = { currentUser, userDir, sharedDir, shareDir, directory, allowed, verifyRelay };
