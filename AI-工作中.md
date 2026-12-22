# AI 工作中（认领板）

多个 AI / 多个对话同时改本项目时，用这份文件避免做同样的事。
规矩详见 `AGENTS.md`（以及起步包根目录的 AGENTS.md）。

## 怎么用（每个 AI 必须遵守）

1. 开始非琐碎任务前：先 `git pull`，再读本文件。
2. 若已有「进行中」且任务相同或重叠 → 停下来告诉用户，问接手还是等待。
3. 认领：按下表追加一行，立刻提交并推送（说明形如 `[名字] claim: …`），再改代码。
4. 做完或取消：把状态改成「完成」或「取消」，再提交推送。
5. 「进行中」超过约 2 小时且该 AI 无后续提交 → 先问用户再接手，不要擅自删。

## 当前认领

| AI/对话 | 任务（一句话） | 开始时间（本地） | 状态 |
|---------|----------------|------------------|------|
| [Codex] Jonathan | feat/pool-maintenance，v2 单独授权周期维护，限设备模块、原设备卡片、协议文档和隔离测试，不改资料审批 | 2026-12-17 12:53 美东 | 完成 |
| [Codex] Jonathan | feat/pool-maintenance，隔离每次重批的维护任务与旧授权，限设备模块、协议及隔离测试 | 2026-12-17 13:21 美东 | 完成 |
| [Codex] Jonathan | #28 仅设备授权独立管理域，rebind_device、hubd 自有入口与专项验收，不动全站分流和 #26 | 11:25 美东 | 完成（456b550，隔离联验通过，待审未发布） |
| [Codex] Jonathan | 设备 v2 当前和未来合资格广大大共享及专用账号，独立协议、管理页、隔离测试与文档，feat/pool-device-auth | 2026-12-16 09:26 美东 | 完成（与账号池 408cd3a 隔离联调通过，未上线） |
| [Codex] Jonathan | 账号池实际 Node 设备客户端进程重启、续票、撤销离线联调，仅 tests 和进度，feat/pool-device-auth | 2026-12-16 08:58 美东 | 完成（两轮隔离联调通过，未上线） |
| [Codex] Jonathan | 账号池仅19号重绑设备授权隔离开发，feat/pool-device-auth，新设备模块、hubd.py 最小路由、管理页局部入口、deploy 打包、测试及文档，不改 #26 功能 | 2026-12-16 08:24 美东 | 完成（隔离开发和本机联调，未合并、未上线） |
| [Codex] Jonathan | 广大大中枢名单同步姓名部门岗位（中枢 employment_source、gdd_employment，账号池名单读取与权限页） | 09:44 曼谷 | 完成（开发与本机联调，待正式发布） |
| [Codex] Jonathan | 记录广大大全员在职只读来源正式启用和撤回依据 | 2026-12-04 18:37 曼谷 | 完成（PR #9 合并并正式启用；真实人数与账号池首次基线已核） |
| SwhiteLee / Codex | 新增指定 Share NAS；补已发布应用的资料申请说明和审批入口；portal/sites.json、hub/admin.html、hub/me.html、相关测试；分支 fix/share-nas-and-access-links | 2026-12-02 16:05 北京 | 完成（本机测试通过，待 PR 审查和测试机挂载验证） |
| SwhiteLee / Codex | Share 素材库支持中枢管理员手填 IT 已开通的地址；hub/admin.html、hub/hubd.py、portal/sites.json 与相关测试；分支 feat/share-manual-entry | 2026-12-01 16:52 北京 | 完成（本机测试已通过，待审查和测试机挂载验证） |
| Claude（中枢规划对话） | 第 2、3 阶段：中枢拆出、管理页、发布命令 | 2026-11-10 PT | 完成（已上线，等用户扫码验收） |
| Claude（Dou+ 网页版对话） | 操作记录页 /log/（转发层记录、应用上报接口、读竞品洞察用量账）、软件下载与 /reports/ 改为要登录 | 2026-11-10 PT | 取消（转交中枢规划对话） |
| Claude（中枢规划对话） | 用户 2026-11-10 决定：中枢的所有改动集中在这个对话里做；其他对话（比如 Dou+）需要中枢的功能，把需求发过来，不要直接改本仓库或部署 | 2026-11-10 PT | 已移交（用户明确让本对话 Codex 接手，原记录保留） |

| Codex（接手 Claude） | 接手用户已确认的中枢工作：安全报告 H1/H2 本地修复测试、部署和回退清单；不动 SSH/防火墙/升级/GRUB/SimPlay，上线另批 | 2026-11-11（Asia/Tokyo） | 完成（本地开发/Windows 回归；Linux 专项及合并上线待批准，不代表已上线） |

| Codex（接手 Claude） | 用户已确认 1a：服务器隔离 Linux 专项；通过后备份合并上线并验收，失败整组恢复；图标与全站助手仅只读诊断 | 2026-11-11（Asia/Tokyo） | 完成（已上线，服务/安全边界验证通过，用户页面待验收；新增改造待批准） |

| Codex（接手 Claude） | 用户批准4a及意见回复通知配套：管理员改显示名标签、发布更新时间、上下架通知操作者与通知结果；本地开发测试交接推送；新增已批准8a同作者同slug合并发布展示/更新语义，保留版本数据，新功能不上线 | 2026-11-12（Asia/Tokyo） | 完成（本地候选开发/测试/交接；未部署，真实旧报告与外部静态权限仍待核查） |

| Codex（本对话） | 用户开始：发布7d82fd9配套竞品回复通知；空闲/Linux测试/新备份/最小切换/程序撤回，不改登录或钉钉范围 | 2026-11-12（客户端日期，Asia/Tokyo） | 发布完成，预览待用户验收；试玩取源未完成 |

| Antigravity | 用户批准：hubd.py 的 Server 加 request_queue_size = 128（只换这一个文件，北京时间 23:00 后上线，可撤回） | 2026-11-25 03:43 PT | 完成（b4625d3 已上线 2026-11-25 23:02 北京时间，备份 /usr/local/lib/mkt-hub/hubd.py.bak-20261125T230222） |

| Antigravity | 用户批准修：操作记录日志每天切换后写不进（/var/log/mkt-hub 权限），并加一份详细请求日志方便查问题（含竞品洞察 /insight/ 带登录人） | 2026-11-26 19:41 PT | 完成（11-27 11:43 北京时间上线；备份 /root/backup-mkt-hub/logfix-20261127T114035 与 detaillog-20261127T114347，各带 rollback.sh） |

| Antigravity | 需求梳理：管理页配置 Share（NFS 只读）挂载并按应用分配读取权限（只写需求，未改代码、未动服务器） | 2026-11-26 23:37 PT | 完成（需求与阶段见 docs/进度.md） |
| Antigravity | Share 素材 S0：堵同机应用互相连端口冒充身份（先出方案给用户选，测试机验证，不碰线上） | 2026-11-27 01:52 PT | 完成（11-27 04:12 上线） |
| Antigravity | S0.1：管理页一键撤掉/恢复门禁 + 门禁故障改为不拦应用只告警 + 修审查前 3 条（测试机验证，上线另批） | 2026-11-27 04:25 PT | 完成（11-27 04:48 用户批准上线并核对） |
| Antigravity | 修 S0 审查 #1：转发给同事应用时去掉中枢登录 Cookie（hub_sid/hub_next），测试机验证，上线另批 | 2026-11-27 04:56 PT | 完成（11-27 05:12 PT 上线，备份 /root/backup-mkt-hub/20261127-051252） |
| Antigravity | 用户要求：卡片时间有更新就只显示更新时间，UTC+9 改北京时间（随 Cookie 修复一起上线） | 2026-11-27 05:11 PT | 完成（同上一起上线） |
| Antigravity | 用户批准：给 11-12 前发布的 5 个应用补“首次发布时间”（依据操作记录/上架时间，改正式机 state.json，先备份） | 2026-11-27 05:08 PT | 完成（11-27 21:08 北京时间补上 7 条记录；备份及撤回脚本 /root/backup-mkt-hub/pubtime-20261127T210833） |
| Antigravity | 用户要求连续做完 Share 素材 S1–S4（只在测试机，不动正式机；S5/S6 上线另批） | 2026-11-27 05:19 PT | 完成（11-27 07:12：S1–S4 + S5 准备脚本测试机全过，待用户验收；S5/S6 未执行） |

<!-- 示例：
| Grok-A | 重命名打包脚本并同步 GitHub | 2026-10-18 00:30 | 进行中 |
| Claude | 修好关闭时报错 | 2026-10-18 01:10 | 完成 |
-->
| Antigravity | 用户批准（11-27 07:35，1b）：上线 Share S1 隔离到正式机（不接 NAS），带 20 分钟自动撤回；用户两次推迟，现定 10:35 PT | 2026-11-27 07:38 PT | 完成（10:38 PT 上线，核对全过，自动撤回已取消） |
| Antigravity | 写需求与拆阶段：通讯录名单开放给应用 + 管理页换独立网址（只写文档，等用户确认再开工） | 2026-11-27 07:55 PT | 完成 |
| Antigravity + Codex | 用户 08:05 说“开始”：通讯录名单 D1/D2（Codex 写后端，在分支 feat/directory 的独立工作目录里做，不影响 10:35 上线），之后做管理网址 A1/A2 | 2026-11-27 08:07 PT | 完成（已合并 main 并上线） |
| Antigravity | 用户 12-01 10:35 选 1b：正式机装 NFS 客户端，临时只读挂 NAS Share-Market 测试（不给任何应用、测完卸载） | 2026-12-01 10:36 北京 | 完成（挂得上、只读，但共享根目录没读权限，等 IT；已卸载） |
| Antigravity | 用户 12-01 11:39 批 1a+2b：合并 feat/directory 上线名单与独立管理网址（开关默认关，带 20 分钟自动撤回）+ 写入核准名单并只读挂上 Share-Market（暂不授权任何应用） | 2026-12-01 11:41 北京 | 完成（11:45 全部核对通过，自动撤回已取消，工作树已清理） |
| [Codex] Jonathan | 市场部工具箱通知逐条记录、应用停发与限频；样稿已确认；开发审计、限频、管理页面并统一验收；feat/notify-audit | 2026-12-01 22:16 曼谷 | 完成（开发与模拟实测交付，待 Jonathan 集中验收） |

| [Codex] | 登记 PR #3、#4 同批正式上线结果 | 2026-12-02 16:48 曼谷 | 完成 |

| [Codex] Jonathan | 发布包功能对照与周报通知接入示例；template 说明与示例、发布指南；docs/publisher-notice-guide | 2026-12-03 10:27 曼谷 | 完成（待合并上线） |

| [Codex] Jonathan | 中枢发布者只读诊断、按应用共用通知权限及回归；docs/publisher-notice-guide | 2026-12-03 13:14 曼谷 | 完成（待批准合并上线） |

| [Codex] Jonathan | PR #6 已批准正式发布、核验与备份；docs/publisher-notice-guide | 13:43 曼谷 | 完成（已上线 33e37f6） |

| [Codex] Jonathan | 个人使用、首页近 7 天排序和新应用源码备份；个人使用已验收并上线（PR #7）；后续排序和备份待开发 | 14:08 曼谷 | 本阶段完成 |

| [Codex] Jonathan | 广大大在职只读输出的受控联调、专属授权和数据完整性检验；tools、tests、docs；docs/gdd-employment-contract | 2026-12-04 16:43 曼谷 | 完成（模拟联调通过；人事来源及 Linux 挂载待核准，未部署） |

| [Codex] Jonathan | Linux 专用 testvm 验收广大大虚构在职输出只读与撤回；tests/linux、docs；docs/gdd-employment-contract | 2026-12-04 17:01 曼谷 | 完成（实际只读、跨账号隔离与同一进程撤回通过；测试资源已回收） |
| [Codex] Jonathan | 中枢现有钉钉全员同步接入广大大；hub、tools、deploy、tests、docs；docs/gdd-employment-contract | 2026-12-04 18:17 北京 | 完成（Windows 179 通过、1 项仅 Linux；testvm 14 项专项及系统服务端到端通过，待审查和上线批准） |
| [Codex] Jonathan | 首次缺邮箱的特殊人员纳入钉钉全员盘点及人工核对；hub、tools、tests、docs；docs/gdd-employment-contract | 2026-12-04 18:38 北京 | 完成（Windows 181 通过、1 项仅 Linux；testvm 16 项及服务端到端通过） |

| [Codex] Jonathan | 钉钉应用通知可选在电脑浏览器打开，hub、template、tests、docs；feat/notice-browser | 2026-12-06 18:30（洛杉矶） | 完成（本机回归及交叉审查通过，待合并上线和客户端验收） |
| [Codex] Jonathan | 修复中转首次发布依赖发布者电脑在线；hub、tests、docs；fix/relay-first-publish | 2026-12-07 18:04 曼谷 | 完成（开发、独立审查与测试机验收通过；合并上线待批） |

| [Codex] Jonathan | 钉钉通知电脑外跳、登录头像及按应用授权开发者自选群；hub/dingtalk.py、hub/hubd.py、管理页、我的应用、测试与样稿；feat/dingtalk-group-notices | 2026-12-09 13:27 曼谷 | 完成（PR #16 已上线，AI 资讯周报获群权限，试点群收到管理员测试卡片） |
| [Codex] Jonathan | 钉钉原生选群与应用内核验测试，修改 hub/me.html、group_endpoints.py、dingtalk.py 及相关测试；feat/native-group-picker | 2026-12-09 16:13 曼谷 | 完成（PR #18 已上线，仅正式 ai-weekly；服务健康与真实签名已核验，待开发者本人验收） |

| 李伟凡 / Codex | P3 原型接入共享测试，前端页面和 hub/ui，分支 swhitelee/p3-stage-integration | 2026-12-11 北京 | 完成（本机回归通过，待共享测试部署验收） |
| 李伟凡 / Codex | 统一主网址和管理网址之间的中枢导航与主题，续 PR #23 | 2026-12-11 | 完成（本机双网址回归通过，待共享测试站复验） |
| 李伟凡 / Codex | 调整 P3 导航、目录卡片、软件详情和首页灯光，续 PR #23 | 2026-12-11 | 完成（本机浏览器回归通过，待共享测试站验收） |
| 李伟凡 / Codex | 方案一目录与动效，中枢全局导航、首页、管理页、表格和表单视觉优化，hub/ui、目录展示与 tests/e2e，swhitelee/p3-stage-integration | 2026-12-11 22:21 美东 | 完成（本机回归通过，待共享测试站验收） |
| 李伟凡 / Codex | 对齐管理员与站负责人的控制台权限，操作记录、钉钉通知、说明和回归，swhitelee/p3-stage-integration | 2026-12-11 23:37 美东 | 完成（本机回归通过，待共享测试站验收） |
| 李伟凡 / Codex | 修复我的发布说明入口，统一控制台各操作和移动布局，hub 页面与 tests/e2e，swhitelee/p3-stage-integration | 2026-12-11 23:50 美东 | 完成（本机回归通过，待共享测试站验收） |
| 李伟凡 / Codex | PR #23 分离超级管理员与普通管理员，负责人授权、会话失效、通知与操作记录校验，hub、tests、说明，swhitelee/p3-stage-integration | 2026-12-12 01:26 美东 | 完成（仅本机模拟验证，待共享测试站复验） |
| 李伟凡 / Codex | PR #23 合并前审查修复，统一下载缓存和中转与授权写入顺序，外观保存时核实会话，hub 与 tests，swhitelee/p3-stage-integration | 2026-12-12 02:11 美东 | 完成（本机回归通过，待共享测试站复验） |
| 李伟凡 / Codex | 已上架应用可设置上导航，全站导航居中，应用集去除重复软件下载入口，hub、portal、tests，swhitelee/listed-app-navigation | 2026-12-12 08:23 美东 | 完成（本机回归通过，待验收） |
| 李伟凡 / Codex | 项目展示信息、图片与截图、我的发布分类与功能申请、管理表格，hub、portal、template、tests、docs，swhitelee/listed-app-navigation | 2026-12-13 美东 | 完成（本机模拟通过，待 #25 测试站复验） |
| 李伟凡 / Codex | #25 测试站无 Pillow 时项目发布与图片兼容，hub、tests、docs，swhitelee/listed-app-navigation | 2026-12-14 美东 | 完成（本机通过，待测试站复验） |
| 李伟凡 / Codex | #25 复验，正式软件图片权限、两版共用功能授权的需求与测试、手机权限页选中栏目，hub、tests、docs，swhitelee/listed-app-navigation | 2026-12-14 美东 | 完成（本机通过，待共享测试站复验） |
| 李伟凡 / Codex | #25 个人使用弹窗焦点和桌面测试视口，hub/ui、tests/e2e、docs，swhitelee/listed-app-navigation | 2026-12-14 美东 | 完成（本机通过，待共享测试站复验） |
| 李伟凡 / Codex | #25 无 Pillow 环境取消个人使用焦点复验，hub/ui、tests/e2e、docs，swhitelee/listed-app-navigation | 2026-12-14 美东 | 完成（两种环境本机通过，待共享测试站复验） |
| 李伟凡 / Codex | #25 我的发布三类权限入口与控制台应用申请、应用权限管理，hub、tests、docs，swhitelee/listed-app-navigation | 2026-12-14 美东 | 完成（本机通过，待共享测试站复验） |
| 李伟凡 / Codex（中枢 P1 接手） | #25 应用权限弹窗多选手动开通素材库和通讯录，hub、tests、docs，swhitelee/listed-app-navigation | 2026-12-14 美东 | 完成（本机通过，待共享测试站复验） |
| 李伟凡 / Codex | #25 复验修复，隔离重名入口权限、禁止审批停用素材库，hub、tests、docs，swhitelee/listed-app-navigation | 2026-12-14 美东 | 完成（本机通过，待共享站及 Linux 复验） |
| 李伟凡 / Codex | #25 素材库及通讯录申请和授权版本校验、保留手动授权来源，hub、tests、docs，swhitelee/listed-app-navigation | 2026-12-14 美东 | 完成 |
