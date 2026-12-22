# 群通知定向发布与回切

本次已核实的程序基线是 `a000165`。包内包括六个已装文件和四个新增群模块。发布工具只停止、启动 `mkt-hub`，安装这十个文件，并用当前上架数据重建首页。

## 开发机打包

在已完成审查和测试的集成提交运行以下 PowerShell 命令。把发布包和上传用的脚本分别放在服务器上仅 root 可写的同一目录。传输后单独核对脚本 SHA256，发布包 SHA256 用打包时打印的值。

```powershell
$cache = 'K:\CodexWork\服务器中枢\group-notice-ui'
New-Item -ItemType Directory -Force $cache | Out-Null
$env:TEMP = $cache
$env:TMP = $cache
$env:TMPDIR = $cache
$env:PYTHONDONTWRITEBYTECODE = '1'
$commit = git rev-parse HEAD
python -B deploy/group-notice-release.py pack --base a000165 --candidate $commit --out "$cache\group-notice-$commit.json"
Get-FileHash -Algorithm SHA256 deploy/group-notice-release.py
```

打包从 Git 提交提取文件。两个版本的首页模板分别由各自提交里的生成器、登记表和模板编译。重用已存在的输出文件名会中止。

## 只读核对、预备份和安装

在正式机已批准的发布目录执行，先填入真实包名及两个独立核对的 SHA256。建议同时在测试机演练这一组命令。

```bash
set -euo pipefail
cd /root/group-notice-release
read -rp '包文件名：' PACKAGE
read -rp '开发机打印的发布包 SHA256：' PACKAGE_SHA
read -rp '开发机算出的脚本 SHA256：' SCRIPT_SHA
printf '%s  group-notice-release.py\n' "$SCRIPT_SHA" | sha256sum --check --strict -
python3 -I -B group-notice-release.py check "$PACKAGE" --sha256 "$PACKAGE_SHA"
```

`check` 核对每个旧文件的原始字节、新增模块是否原本缺失，以及正式首页是否等于旧模板加当前上架应用。报告漂移时保留现场，核对差异后再决定如何发布。从无群模块的基线升级时，`check`、`prepare`、`apply` 还会检查 `/var/lib/mkt-hub/group-notices.sqlite3` 及同名的 `-wal`、`-shm`、`-journal` 文件。任一目录项存在都会中止，包括链接目标已丢失的情况。`apply` 在停服后、写程序前会再查一次。

核对通过后，先在中枢保持服务期间创建备份：

```bash
python3 -I -B group-notice-release.py prepare "$PACKAGE" --sha256 "$PACKAGE_SHA"
```

把它打印的完整备份目录和可直接执行的回切命令交给 Jonathan 作最后上线确认。每次 `prepare` 都会新建一个专属目录。得到这次上线确认后，填入刚才确认的同一个目录并安装：

```bash
read -rp '已核验并获确认的备份目录：' BACKUP
python3 -I -B group-notice-release.py apply "$PACKAGE" --sha256 "$PACKAGE_SHA" --backup "$BACKUP"
```

安装前先验证原服务健康，并核对指定备份的基线、候选提交、每个新旧文件的校验值、原文件权限和首页快照。停稳中枢后会复查备份及基线。期间若有正常上架或下架，以此刻的应用列表生成首页；出现程序或人工首页改动会中止。安装后逐文件核验，启动服务并验证 `/hub/health` 返回有效 JSON。复制、启动或健康检查出错会自动尝试恢复旧程序，并再次验证旧版本健康。终端中断或自动回切未完成时，保留输出的备份目录，按下节处理。

## 手动回切

在同一发布目录执行，将上一步打印的完整备份路径作为输入。

```bash
read -rp '预备份时打印并用于此次安装的目录：' BACKUP
python3 -I -B group-notice-release.py rollback "$BACKUP"
```

回切验证旧文件备份及当前文件是否属于这次变更，恢复原文件、权限和所有者，移除这次新增且内容匹配的四个模块。首页根据回切时的上架应用重新生成。业务目录、SQLite 数据、nginx 配置、环境文件和其他服务均不在写入清单中。

### 回切后再次升级

旧版 `a000165` 允许删除应用后按原名重建，期间不会更新群授权或绑定。回切本身保留运行期间创建的整套群数据库。再次升级时若提示「历史群通知数据库」，停止安装并保留现场。

1. 制订单独的数据归档和撤回方案，提交管理员批准。确认所有写入方已停止后，保留主库、实际存在的全部伴随文件以及文件权限等信息。遇到符号链接，先核实归属和真实位置。
2. 对归档逐文件复核大小和 SHA256。使用独立的归档副本验证 SQLite 完整性及可读性。确认可恢复后，在获批的维护步骤中将整套历史数据移出运行路径，并保留归档。
3. 再运行本发布工具的 `check` 和 `prepare`，用新库启动。管理员按现有应用重新授权，由各开发者本人重新绑定接收群。
4. 如需恢复某条历史授权或绑定，另行审查可追溯的应用删除与创建记录、开发者身份及群资格，逐条确认后再处理。相同的应用名或路径不足以证明应用仍为同一份。

群绑定 Stream 沿用现有服务环境 `DINGTALK_GROUP_STREAM` 的显式配置。这组命令不设置它。中枢健康检查验证进程和 HTTP 接口；Stream 接通、管理员开关、开发者加群和钉钉群内实际收件须按试点方案另行验收。

## 离线验证

在仓库根目录、项目 K 盘临时目录已设置的环境中执行：

```text
python -B tests/linux/group_notice_release_test.py -v
```

测试使用临时程序目录、Git 仓库、实际首页卡片生成函数及模拟服务。覆盖精确打包、不停服预备份和复用、基线或候选不符时中止、SHA256 拦截、程序与首页漂移、备份损坏、健康失败自动回切、异常停服恢复、历史主库及伴随文件和断链拦截、停服时才出现历史库，以及回切保留新增上架应用与实际创建的 SQLite 数据库。没有远程操作。
