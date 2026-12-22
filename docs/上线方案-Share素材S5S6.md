# Share 素材 S5/S6 · 正式上线方案（草案，**等 Jonathan 批准，未执行**）

> 状态：**S5a 已于 2026-11-27 10:38 PT（北京 11-28 02:38）上线**，核对全过、自动撤回已取消；备份 /root/backup-mkt-hub/20261127-103714，应用旧配置 /etc/mkt-hub/unit-backup-20261128-023755-541328。**S5b 已于 2026-12-01 11:45 北京上线**：已写 `/etc/mkt-hub/share-exports.json` 并在中枢登记挂载 `market`（`/mnt/hub-share/market`，只读、未授权任何应用）；S6 试点等测试应用上线后进行。
> 更新：2026-11-27 06:55 PT——加了“上线顺序必须先停中枢再重建”（见 S5 步骤），重建脚本已在测试机通过。

## 上线会改什么
- 正式机装 `nfs-common`（带 rpcbind，挂 NFS 要用）。
- 中枢换成 S1–S4 的新代码（core.py / ops.py / hubd.py / admin.html / me.html / 模板）。
- **所有现有同事应用的服务配置重新生成并逐个重启**：新配置会挡住 `/mnt`、`/media`、`/run/media` 等目录（S1 隔离），否则以后挂上 NAS，没批准的旧应用也能看到。每个应用会断几秒。
- 新增 IT 核准名单 `/etc/mkt-hub/share-exports.json`（只写 IT 确认过的地址，管理页只能从这里选）。
- 最后一步才在管理页登记并挂上真实 NAS 的 Share-Market（只读）。

## 为什么顺序很重要（新发现）
新中枢一启动，就会自己把所有 Python/Node 应用的配置换成新的并重启；某个应用在新配置下起不来，它会**直接停掉**这个应用（宁可停，也不让它看到不该看的）。
所以不能“直接部署、让中枢自己弄”，而要：**先停中枢 → 放新代码但不启动 → 用重建脚本一个一个换（起不来就恢复旧配置并停下）→ 最后才启动中枢**。这时配置都已经是新的，中枢启动不会再重启任何应用。

## 上线前要准备好的
1. **IT 确认**（`docs/给IT的请求-NAS只读共享.md`）：
   - `10.163.0.55:/volume3/Share-Market` 只读开放给 192.168.0.76，开 root_squash。
   - 支持 NFS v3，rpcbind(111)/mountd/2049 端口对这台服务器开放（选 v3：测试机上 NAS 断线约 10 秒报错，v4.2 卡 200 秒；正式环境以实测为准）。
   - 应用账号（mktapp 开头）用"其他人"权限能读到文件。
   - 最好只让 192.168.0.76 连这个导出（防止应用绕过服务器直连 NAS——服务器这边挡不住）。
2. ✅ **重建所有应用配置的脚本** `deploy/share-regen-units`：已写好，测试机 4 项通过（预览不改东西、在跑的换进程、停着的保持停、起不来的恢复旧配置并停下）。
3. ✅ **部署时不启动中枢**的选项 `deploy.sh --no-start`（测试机通过：选项顺序、停服核实失败会中断、保持停服、不带选项照旧启动），和**只撤 Share 的撤回脚本** `deploy/share-rollback.sh`（测试机演练通过：预览不改东西；应用配置逐字节恢复、挂载和开机项清干净、在跑的应用换进程且页面 200、停着的保持停、旧中枢启动）。旧中枢读新的 state.json 不报错（Codex 用旧代码实测）。
   - 用法：`bash deploy/deploy.sh --no-start <管理员邮箱>`；服务器上 `share-regen-units --dry-run`，再 `share-regen-units && systemctl start mkt-hub`。
   - 撤回：`bash $BK/share-rollback.sh --dry-run $BK $UNITS`，再去掉 `--dry-run`（BK=部署备份目录，UNITS=重建脚本的配置备份目录）。
4. 查现有应用的密钥文件里有没有 `HUB_` 开头的变量（新代码会过滤掉 `HUB_SHARE_*`，正常应用不该有，有的话先告诉你）。

## S5a 只上隔离，不接 NAS（Jonathan 11-27 07:35 选 1b，定 08:35 PT / 北京 00:35 上线，要求能回退）
预检（07:36，只读）：正式机 systemd 259；9 个应用在跑、本机 HTTP 都 200、**现在都能看到 /mnt**；密钥文件里没有 `HUB_` 变量；正式机程序和仓库比，只差 S1–S4 改动（core/ops/hubd/admin/me + 模板），mkt.conf 相同、转发生成函数没改；快照存 `/root/share-before-precheck/`。
不做：不装 nfs-common、不写核准名单、不挂 NAS。
1. 本机 `bash deploy/deploy.sh --no-start yuhanzheng@bolegames.com`（备份到 `/root/backup-mkt-hub/<时间>`，含全部应用配置 `app-units/`；中枢停）。
2. 立刻放 20 分钟自动撤回：`systemd-run --unit=mkt-share-autorb --on-active=20min` 跑 `share-rollback.sh <BK> <本次重建备份或 BK/app-units>`。
3. `share-regen-units --dry-run` 看预览 → `share-regen-units && systemctl start mkt-hub`。
4. 核对：9 个应用 active、本机 HTTP 有应答、**都显示 mnt-blocked**；中枢起来后 30 秒应用进程号不再变；`/hub/auth` 401；`mkt-apps.conf` 与备份一致。
5. 都对 → `systemctl stop mkt-share-autorb.timer` 取消自动撤回。任何一步不对 → 立即 `bash <BK>/share-rollback.sh <BK> <备份>`，再告诉你。

## S5 步骤（正式机）
1. 只读快照到 `/root/share-before/`：`systemctl list-units 'mkt-app-*'`、各应用健康检查、进程号、`findmnt`、`/etc/systemd/system/mkt-app-*.service` 原文件、state.json。
2. 放 15 分钟自动撤回定时器（同 S0 做法，到点跑 share-rollback.sh），保持 SSH 窗口不关。
3. 装 `nfs-common`。
4. `bash deploy/deploy.sh --no-start`：自带备份到 `/root/backup-mkt-hub/<时间>`，停中枢、放新代码，**不启动中枢**。这期间所有人打不开中枢和应用（nginx 每次都要问中枢登录状态），预计 5–10 分钟。
5. `share-regen-units --dry-run` 看要改哪些应用 → 正式跑。任何一个起不来就恢复它的旧配置并停下，告诉你。
6. `systemctl start mkt-hub`，确认中枢启动后没有再重启任何应用（进程号不变）。
7. 核对：8 个应用页面都能打开；`systemctl show` 里能看到新的隔离设置；管理页能打开，"Share 素材库"一节显示"IT 还没给核准名单"或名单。
8. 写 `/etc/mkt-hub/share-exports.json`（只写 IT 确认的一条）。
9. **到这里先停**，告诉你结果；你同意后再登记真实 NAS（管理页点"登记并挂上"），看到"已挂上"。
10. 都正常 → 取消自动撤回。

## S6 试点（只接一个应用）
- 选提需求同事的一个应用，在 app.json 写 `"shares": ["market"]` 发布。
- 内测和正式都要验：
  1. 没批准时读不到 `/share/market`；
  2. 管理页批准后读得到；
  3. 读不到隔壁目录（其他导出、`/mnt` 下别的东西），写不进 `/share/market`；
  4. 撤回后读不到；
  5. 两个账号直接请求同一份受限素材，一个允许一个拒绝（应用自己按 X-Hub-User 判断）。
- 再验一次 NAS 断线（请 IT 配合或临时挡端口——**挡端口要动防火墙，需另外批准**）：中枢登录、其他应用、发布照常。

## 出问题怎么撤
- 只撤 Share：管理页停用库（所有应用马上读不到，然后卸载）；管理页打不开就跑 `deploy/share-rollback.sh`（卸挂载 → 恢复旧应用配置 → 逐个重启核实 → 恢复旧中枢）。
- 整个退回旧中枢：`bash deploy/rollback.sh <备份时间>`（会停中枢和全部应用，只在最坏情况用）。
- 15 分钟内来不及，自动撤回定时器会执行。

## 已知风险（需要你知道）
- **重启所有应用**：每个应用断几秒；某个应用在新隔离设置下起不来（比如它自己在读 `/mnt`），重建脚本会停下并报告，那个应用按旧配置恢复。
- **部署期间中枢停几分钟，所有应用都打不开**：每次打开应用，nginx 都要先问中枢“这人登录了没”（auth_request），中枢停着就全部打不开（应用进程本身还在跑，数据不受影响）。建议挑下班或没人用的时候，预计 5–10 分钟（8 个应用逐个重建，每个十几秒）。
- **同源风险（老问题 #4）**：管理页和同事应用在同一个网址下，同事应用里的网页脚本理论上能借管理员登录状态点管理页按钮（比如批准素材）。建议以后把管理页换成独立子域名，需要你决定（不在这次范围）。
- 应用能不能绕过服务器直连 NAS，取决于 NAS 只认 192.168.0.76——要 IT 确认。
- 子文件夹授权不做；一个库批准了就是整个导出只读可见。
- 按人限制（谁能看哪些素材）由应用自己按 `X-Hub-User` 判断，中枢只按应用授权。
