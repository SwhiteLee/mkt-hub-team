# 服务器中枢（192.168.0.76）

## 中枢服务（2026-11-10 上线）

| 东西 | 位置 |
|---|---|
| 管理页 | https://mkt.bolegames.com/admin/ （公司扫码登录，只有 /var/lib/mkt-hub/state.json 里 admins 的人能进） |
| 中枢程序 | 服务器 /usr/local/lib/mkt-hub（源码 hub/），服务 `mkt-hub`，只听 127.0.0.1:8100 |
| 网址转发 | 主配置由 portal/build_portal.py + sites.json 生成 → /etc/nginx/sites-available/mkt.conf；同事应用的转发由中枢写 /etc/nginx/mkt-apps.conf |
| 主页 | /opt/mkt-portal/index.html，由中枢用 /usr/local/lib/mkt-hub/index.base.html 填入上架的应用生成 |
| 应用 | /data/apps/<id>/{release,deps,data}；服务 mkt-app-<id>；账号 mktapp<端口>；端口 9100–9299；密钥 /etc/mkt-hub/secrets/<id>.env |
| 发布脚本 | publish/publish.py（给同事的 AI 用） |
| 上线 / 撤回 | `bash deploy/deploy.sh 管理员邮箱` / `bash deploy/rollback.sh 备份时间` |

登录：Bole Auth 只登记了一个回调 /login/sso。现在先到中枢：中枢发起的登录（管理页、同事应用）中枢自己核实；其余（竞品洞察发起的）原样转到 /insight/login/sso。两处都不记访问日志。


这个文件夹以后会成为“中枢”项目：主页、网址转发、统一登录、发布命令、管理页、整机备份。现在先放整机备份。
不写任何密码和密钥。

## 整机备份（2026-11-10 上线）

- 做什么：每天把系统盘上重要的东西备份到新硬盘 `/data/backup/system/`。
- 备份范围：`/etc /opt /root /home /srv /var/www /var/spool/cron /var/lib/private /var/lib/simplay-* /var/lib/competitor-workbench /usr/local/sbin /usr/local/bin /var/lib/mkt-hub /data/apps`（应用只备份 release 和 data，依赖和临时文件不备份）。
  不备份：`/root/.npm`、各种 `.cache`、`/opt/google`（Chrome，可重装）。
- 时间：每天 02:30（北京时间），随机推迟最多 5 分钟；关机错过会在开机后补跑。低优先级运行，不重启任何服务。
- 方式：rsync 快照，没变的文件和上一份共用（硬链接）。第一份约 4.2GB，之后每天只多几十 MB。
  SQLite 数据库用在线备份接口另拷一份一致的副本，并做 `quick_check`。
- 保留：最近 14 份每天；再往前每周最后一份，保留约 60 天。
- 安全：`/data/backup` 只有 root 能读（里面有发行签名私钥、授权私钥、令牌）。以后放到 `/data` 的应用和同事账号都读不到。
- 只防系统盘坏；两块盘可能在同一台物理机上，**整台机器坏了会一起丢**。发行签名私钥仍建议另存一份到离线介质。

| 东西 | 位置 |
|---|---|
| 脚本 | 服务器 `/usr/local/sbin/server-backup`（本文件夹 `backup/` 是源码） |
| 定时 | `server-backup.timer` / `server-backup.service` |
| 最新一份 | `/data/backup/system/latest` |
| 状态 | `/data/backup/system/status.json`（ok、大小、份数） |
| 数据库检查结果 | `/data/backup/system/latest/_meta/sqlite-check.txt` |
| 软件包清单等 | `/data/backup/system/latest/_meta/` |

常用：

```bash
ssh sp cat /data/backup/system/status.json
ssh sp systemctl list-timers server-backup.timer --no-pager
ssh sp systemctl start server-backup.service   # 手动跑一次
```

恢复某个文件（先放临时位置核对，再决定是否覆盖线上，覆盖线上前先停对应服务并告诉用户）：

```bash
ssh sp cp -a /data/backup/system/latest/etc/nginx/sites-available/mkt.conf /tmp/
```

撤回：`systemctl disable --now server-backup.timer`；删 `/etc/systemd/system/server-backup.service`、`.timer`、`/usr/local/sbin/server-backup`、`/data/backup/system`。

### 上线验收（2026-11-10）

- 第一次 104 秒、4.2GB；第二次 5 秒、只多 30MB。
- 恢复演练（只在临时目录）：SimPlay 授权库、发行目录库、竞品洞察库取回后检查正常，每张表行数和线上一致；
  nginx、SimPlay 发行和授权配置、发行私钥备份、8443 当前版本、`/usr/local/sbin` 逐文件校验一致；权限保留；普通用户读不到备份。
- 备份期间所有服务正常运行，没有重启。
- GNOME 桌面的 nautilus 标签库用了特殊排序规则，无法做一致副本，只保留原样拷贝（不影响任何服务）。
- 原有的 SimPlay 备份（`/root/simplay-backups`）、竞品洞察备份（共享盘）都没动，继续运行。


## 2026-11-11 安全修复候选（本地，未上线）

- H1 在 core.py 拦展示字段控制字符并验证所有启动指令字段；ops.py 在切换 release 之前生成/验证服务配置；无在线提权验证。
- H2 仅本批竞品洞察采用受文件权限保护的 Unix socket：sites.json 的 /insight/ 后台和旧 SSO 转发目标一起换，build_portal.py 给旧回调显式清空四个身份头；open_paths 自动派生同一目标，采集 token 规则不变。必须与竞品仓库的 app.py/server.py 和 deploy/trusted-proxy.conf 同批上线。
- 不能把新 sites.json 单独推线上，否则工作台会打不开；本批不执行整个 deploy/deploy.sh。具体候选清单、空闲检查、Linux 假数据测试、私有备份和整组回退，见竞品洞察仓库 docs/服务器运维.md 的「2026-11-11 合并上线候选」。
- 未处理项统一记 docs/进度.md：无恢复控制台不动 SSH/防火墙/GRUB/升级，不动 SimPlay；socket 不是浏览器同源隔离，也不代表所有第三方应用已支持只读。

## 2026-11-12 名称标签、发布更新和通知候选（未上线）

- 用户批准4a/8a及竞品意见回执配套；46项本地回归和me/admin两尺寸假数据浏览器通过，真实通知/生产环境未验。先读进度顶部，旧安全候选章节不代表本次已上线。
- 我的发布按owner_slug+slug合并展示，不删物理版本；下架更新必须relist_confirm=true，原id/网址/port/allow/perm/业务数据保留，display_name/display_group更新时保留。未知首发不编造。
- 上下架单人通知作者并写操作者/时间，结果未知不报已读/不自动重发；notify的wait=true回传状态，旧异步调用兼容。登录/钉钉范围不变。
- 新增上线另批：先可信核验SSH主机指纹恢复连接（严格校验失败未绕过），检查空闲/基线/Linux回归，做新私有源码备份/首页恢复方案；仅换批准清单，不运行完整deploy/重发同事应用。撤回只还本批程序/模板，不拿旧state覆盖其后用户/权限/发布；与竞品新回执组合验收。竞品独立/reports旧静态权限未核验。

## 2026-11-12 管理功能正式发布

- 7d82fd9中枢4程序文件及首页署名CSS已配合竞品f187c32正式上线；46项Linux隔离通过，23文件候选/恢复演练及正式服务/鉴权核验通过。旧章节“未上线/SSH失败”不再代表现状；严格主机验证已恢复，未改SSH持久设置。
- 新备份/root/backup-competitor-workbench/management-20261113T031445Z。实际撤回须另获批准：`python3 -B /root/backup-competitor-workbench/management-20261113T031445Z/rollback.py restore`；仅还本批程序/模板，用当前apps建首页，不能还旧state/发布/权限/反馈/任务。
- 完整发布脚本与manifest归档在竞品仓库docs/运维脚本/management-20261112；不运行整个deploy、不重发同事应用。真实钉钉尚未发送验证，accepted不等于已读，不改变原通知模式或人员范围。独立旧报告8090已有登录门禁，旧档案角色限制仍待验收。
