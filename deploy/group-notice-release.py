"""市场中枢群通知定向发布工具。用 --help 查看打包、只读核对、安装与回切用法。"""
import argparse
import contextlib
import hashlib
import http.client
import importlib.util
import json
import os
import re
import shlex
import stat
import subprocess
import sys
import tempfile
import time
from pathlib import Path

FILES = ("hubd.py", "dingtalk.py", "group_endpoints.py", "group_notices.py", "group_stream.py",
         "group_stream.mjs", "me.html", "notices.html", "template/AGENTS.md", "index.base.html")
MARKER = "<!--HUB-APPS-->"
LIB = Path("/usr/local/lib/mkt-hub")
BACKUPS = Path("/root/backup-mkt-hub")
HEX = re.compile(r"[a-f0-9]{64}")


def digest(data):
    return hashlib.sha256(data).hexdigest() if data is not None else None


def dump(data):
    return json.dumps(data, ensure_ascii=False, indent=2).encode("utf-8") + b"\n"


def git(repo, *args):
    return subprocess.check_output(["git", "-C", str(repo), *args])


def blob(repo, revision, name):
    if not git(repo, "ls-tree", revision, "--", name):
        return None
    return git(repo, "show", revision + ":" + name)


def files_at(repo, revision):
    result = {}
    for name in FILES:
        if name != "index.base.html":
            result[name] = blob(repo, revision, name if name.startswith("template/") else "hub/"+name)
    # 每个版本均使用该版本的登记表、生成器和模板。临时生成物不写入工作树。
    with tempfile.TemporaryDirectory() as folder:
        path = Path(folder)
        for name in ("build_portal.py", "sites.json", "index.template.html"):
            (path / name).write_bytes(git(repo, "show", revision + ":portal/" + name))
        subprocess.run([sys.executable, "-I", "-B", str(path / "build_portal.py")],
                       cwd=path, stdout=subprocess.DEVNULL, check=True)
        result["index.base.html"] = (path / "out/index.base.html").read_bytes()
    return result


def pack(repo, base, candidate, output):
    base, candidate = [git(repo, "rev-parse", "--verify", "--end-of-options", ref+"^{commit}").decode().strip()
                       for ref in (base, candidate)]
    old, new = files_at(repo, base), files_at(repo, candidate)
    before = {name:digest(data) for name,data in old.items()}
    files = {}
    for name in FILES:
        if new[name] is None:
            raise ValueError("候选提交缺少 "+name)
        files[name] = {"before":before[name], "text":new[name].decode("utf-8")}
    package = dump({"version":1, "base":base, "candidate":candidate, "files":files})
    with output.open("xb") as dest:
        dest.write(package)
    print("基线",base,"候选",candidate)
    print("发布包 SHA256",digest(package))


def read_bundle(path, expected_hash):
    raw = path.read_bytes()
    if not HEX.fullmatch(expected_hash) or digest(raw) != expected_hash:
        raise ValueError("发布包 SHA256 校验失败")
    bundle = json.loads(raw)
    if bundle.get("version")!=1 or set(bundle["files"])!=set(FILES):
        raise ValueError("发布包清单无效")
    for name,record in bundle["files"].items():
        if (record["before"] is not None and not HEX.fullmatch(record["before"])) or not isinstance(record["text"],str):
            raise ValueError("发布包记录无效 "+name)
    return bundle


def contents(path):
    if path.is_symlink() or path.parent.is_symlink():
        raise ValueError("包含符号链接，请人工核对 "+str(path))
    if not path.exists():
        return None
    if not path.is_file():
        raise ValueError("目标不是普通文件 "+str(path))
    return path.read_bytes()


def install(path, data, mode=0o644, owner=None):
    if data is None:
        if path.exists():
            path.unlink()
        return
    with tempfile.NamedTemporaryFile(dir=path.parent, delete=False) as stream:
        tmp = Path(stream.name)
        try:
            stream.write(data)
            stream.flush()
            os.fsync(stream.fileno())
        except BaseException:
            stream.close()
            tmp.unlink()
            raise
    try:
        if path.suffix == ".py" and path.exists() and int(path.stat().st_mtime) == int(tmp.stat().st_mtime):
            # 服务重启后 Python 不能按相同秒数及文件大小误用原程序的缓存。
            stamp = int(path.stat().st_mtime) + 1
            os.utime(tmp, (stamp, stamp))
        if owner and hasattr(os,"chown"):
            os.chown(tmp,*owner)
        os.chmod(tmp,mode)
        os.replace(tmp,path)
    finally:
        if tmp.exists():
            tmp.unlink()


class SystemService:
    @staticmethod
    def control(*args):
        return subprocess.run(["systemctl",*args],check=True,stdout=subprocess.PIPE,timeout=60).stdout.strip()

    def stop(self):
        self.control("stop","mkt-hub")
        state=self.control("show","-p","ActiveState","--value","mkt-hub")
        pid=self.control("show","-p","MainPID","--value","mkt-hub")
        if state!=b"inactive" or pid!=b"0":
            raise RuntimeError("未能核实中枢已停止")

    def start(self):
        self.control("start","mkt-hub")

    def healthy(self):
        for _ in range(20):
            conn=http.client.HTTPConnection("127.0.0.1",8100,timeout=2)
            try:
                self.control("is-active","--quiet","mkt-hub")
                conn.request("GET","/hub/health")
                response=conn.getresponse()
                if response.status==200 and isinstance(json.loads(response.read()),dict):
                    return
            except (OSError, ValueError, subprocess.CalledProcessError, http.client.HTTPException):
                pass
            finally:
                conn.close()
            time.sleep(0.5)
        raise RuntimeError("中枢服务或本机 /hub/health 健康检查失败")


class Target:
    def __init__(self,lib,home,state,backups,service):
        self.lib,self.home,self.state,self.backups,self.service=lib,home,state,backups,service

    def render(self,template=None):
        template=contents(self.lib / "index.base.html") if template is None else template
        if not template or template.count(MARKER.encode())!=1:
            raise ValueError("首页模板缺少唯一的应用列表位置")
        spec=importlib.util.spec_from_file_location("release_home_core",self.lib / "core.py")
        core=importlib.util.module_from_spec(spec)
        spec.loader.exec_module(core)
        apps=json.loads(self.state.read_bytes())["apps"]
        domain=json.loads((self.lib / "sites.json").read_bytes())["domain"]
        return template.replace(MARKER.encode(), core.homepage_cards(apps,domain).encode("utf-8"))

    def check_files(self,bundle):
        differences=[]
        for name in FILES:
            if digest(contents(self.lib/name))!=bundle["files"][name]["before"]:
                differences.append(name)
        if differences:
            raise ValueError("线上程序发生漂移："+", ".join(differences))
        if contents(self.home)!=self.render():
            raise ValueError("已发布首页与旧模板及当前上架应用不符，检测到漂移")

    def check(self,bundle):
        self.check_files(bundle)
        if bundle["files"]["group_notices.py"]["before"] is not None:
            return
        # 旧中枢不会随应用删除而撤销群授权，同名新应用可能被历史库当成旧应用。
        for suffix in ("", "-wal", "-shm", "-journal"):
            path=self.state.parent / ("group-notices.sqlite3"+suffix)
            try:
                path.lstat()  # 包括断开的符号链接；只检查目录项，不打开数据库。
            except FileNotFoundError:
                continue
            raise ValueError("发现历史群通知数据库或伴随文件："+path.name+"。请先单独归档并核验，再重新授权和绑定。")

    def prepare(self,bundle):
        self.check(bundle)
        self.backups.mkdir(exist_ok=True,parents=True)
        path=Path(tempfile.mkdtemp(prefix="group-notice-",dir=self.backups))
        files=path/"files"
        (files/"template").mkdir(parents=True)
        records={}
        for name in FILES:
            source=self.lib/name
            info=bundle["files"][name]
            raw=contents(source)
            if digest(raw)!=info["before"]:
                raise ValueError("备份前发生漂移："+name)
            record={"old":info["before"], "new":digest(info["text"].encode("utf-8"))}
            if raw is not None:
                st=source.stat()
                record.update(mode=stat.S_IMODE(st.st_mode),owner=[st.st_uid,st.st_gid])
                (files/name).write_bytes(raw)
            records[name]=record
        snapshot=contents(self.home)
        if snapshot!=self.render():
            raise ValueError("备份时首页发生变化，请重新核对")
        (path/"index.snapshot.html").write_bytes(snapshot)
        (path/"manifest.json").write_bytes(dump({"base":bundle["base"],"candidate":bundle["candidate"],
                                                "snapshot_sha256":digest(snapshot),"files":records}))
        self.verified_backup(path,bundle)
        self.check(bundle)
        print("已核验备份",path,flush=True)
        return path

    def verified_backup(self,path,bundle=None):
        if path.resolve().parent!=self.backups.resolve() or path.is_symlink() or not path.name.startswith("group-notice-"):
            raise ValueError("备份目录不正确")
        manifest=json.loads(contents(path/"manifest.json"))
        if bundle and (manifest.get("base"),manifest.get("candidate"))!=(bundle["base"],bundle["candidate"]):
            raise ValueError("备份的基线或候选版本与发布包不符")
        if bundle or "snapshot_sha256" in manifest:
            snapshot_hash=manifest.get("snapshot_sha256")
            if not isinstance(snapshot_hash,str) or not HEX.fullmatch(snapshot_hash) or digest(contents(path/"index.snapshot.html"))!=snapshot_hash:
                raise ValueError("备份首页快照校验失败")
        records=manifest["files"]
        if set(records)!=set(FILES):
            raise ValueError("备份清单不全")
        old={}
        for name,record in records.items():
            raw=contents(path/"files"/name)
            if digest(raw)!=record["old"] or not HEX.fullmatch(record["new"]):
                raise ValueError("备份校验失败："+name)
            if bundle:
                wanted=bundle["files"][name]
                if record["old"]!=wanted["before"] or record["new"]!=digest(wanted["text"].encode("utf-8")):
                    raise ValueError("备份与发布包的文件校验值不符："+name)
                if raw is not None:
                    st=(self.lib/name).stat()
                    if record.get("mode")!=stat.S_IMODE(st.st_mode) or record.get("owner")!=[st.st_uid,st.st_gid]:
                        raise ValueError("自预备份后文件权限或所有者发生漂移："+name)
            old[name]=raw
        return records,old

    def rollback_inputs(self,path):
        records,old=self.verified_backup(path)
        for name,record in records.items():
            if digest(contents(self.lib/name)) not in (record["old"],record["new"]):
                raise ValueError("回切前程序发生漂移："+name)
        return records,old

    def restore_stopped(self,path):
        records,old=self.rollback_inputs(path)
        for name,raw in old.items():
            record=records[name]
            install(self.lib/name,raw,record.get("mode",0o644),record.get("owner"))
        rendered=self.render()
        install(self.home,rendered)
        if contents(self.home)!=rendered or any(contents(self.lib/name)!=raw for name,raw in old.items()):
            raise RuntimeError("回切后文件核验失败")

    def check_rollback(self,path):
        _,old=self.rollback_inputs(path)
        # 回切前保留手工编辑。中途断电时模板和首页可能分别在旧、新版。
        known={self.render(old["index.base.html"]), self.render(), contents(path/"index.snapshot.html")}
        if contents(self.home) not in known:
            raise ValueError("回切前首页发生漂移，请核对")

    def rollback(self,path):
        self.check_rollback(path)
        self.service.stop()
        try:
            self.check_rollback(path)
        except BaseException:
            self.service.start()
            raise
        self.restore_stopped(path)
        self.service.start()
        self.service.healthy()

    def apply(self,bundle,backup=None):
        if backup is None:
            path=self.prepare(bundle)
        else:
            path=backup
            self.check(bundle)
            self.verified_backup(path,bundle)
            print("已复核并复用备份",path,flush=True)
        try:
            self.service.stop()
            self.check(bundle)  # 停稳后再核对，避免覆盖并发发布。
            self.verified_backup(path,bundle)
        except BaseException:
            self.service.start()
            self.service.healthy()
            raise
        try:
            for name,record in bundle["files"].items():
                install(self.lib/name,record["text"].encode("utf-8"))
            rendered=self.render()
            install(self.home,rendered)
            if contents(self.home)!=rendered:
                raise RuntimeError("安装后首页核验失败")
            for name,record in bundle["files"].items():
                if contents(self.lib/name)!=record["text"].encode("utf-8"):
                    raise RuntimeError("安装结果核验失败："+name)
            self.service.start()
            self.service.healthy()
        except BaseException:
            print("发布未通过，正在回切，备份",path,file=sys.stderr,flush=True)
            self.service.stop()
            self.restore_stopped(path)
            self.service.start()
            self.service.healthy()
            raise
        return path


@contextlib.contextmanager
def mutation_lock():
    import fcntl
    with open("/run/lock/mkt-hub-group-notice.lock","a") as lock:
        fcntl.flock(lock,fcntl.LOCK_EX|fcntl.LOCK_NB)
        yield


def main():
    parser=argparse.ArgumentParser(description=__doc__)
    sub=parser.add_subparsers(dest="command",required=True)
    build=sub.add_parser("pack",help="本机从已审核 Git 提交生成发布包")
    build.add_argument("--repo",type=Path,default=Path("."))
    for flag in ("base","candidate"):
        build.add_argument("--"+flag,required=True)
    build.add_argument("--out",type=Path,required=True)
    for verb,help_text in (("check","服务器只读核对"),("prepare","不停服创建并核验备份"),("apply","核验并安装；失败自动回切")):
        p=sub.add_parser(verb,help=help_text)
        p.add_argument("bundle",type=Path)
        p.add_argument("--sha256",required=True)
        if verb=="apply":
            p.add_argument("--backup",type=Path,help="复用 prepare 已验证的备份目录")
    undo=sub.add_parser("rollback",help="从已验证备份恢复程序，用当前上架应用重建首页")
    undo.add_argument("backup",type=Path)
    args=parser.parse_args()
    if args.command=="pack":
        pack(args.repo,args.base,args.candidate,args.out)
        return
    service=SystemService()
    target=Target(LIB,Path("/opt/mkt-portal/index.html"),Path("/var/lib/mkt-hub/state.json"),BACKUPS,service)
    if args.command=="rollback":
        with mutation_lock():
            target.rollback(args.backup)
        print("回切通过")
        return
    bundle=read_bundle(args.bundle,args.sha256)
    target.check(bundle)
    if args.command=="check":
        print("发布包、旧程序、旧首页与当前上架数据核对通过")
        return
    with mutation_lock():
        if args.command=="prepare":
            backup=target.prepare(bundle)
            print("预备份完成。")
        else:
            service.healthy()
            backup=target.apply(bundle,args.backup)
            print("安装和健康检查通过。")
    print("回切命令：",shlex.join(["python3","-I","-B",str(Path(__file__).resolve()),"rollback",str(backup)]))


if __name__=="__main__":
    sys.dont_write_bytecode=True
    try:
        main()
    except (OSError,ValueError,KeyError,RuntimeError,subprocess.SubprocessError) as error:
        print("终止：",error,file=sys.stderr)
        sys.exit(1)
