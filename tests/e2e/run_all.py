"""一键跑页面联调：起一个全新的本机测试中枢 + 无头 Edge，跑 run.mjs，跑完都关掉。
用法：python tests/e2e/run_all.py
每次都是全新数据（临时目录），所以可以反复跑。截图位置见 run.mjs（E2E_SHOTS）。"""
import os
import shutil
import socket
import subprocess
import sys
import tempfile
import time
from pathlib import Path

HERE = Path(__file__).resolve().parent
EDGE = r"C:\Program Files (x86)\Microsoft\Edge\Application\msedge.exe"


def wait_port(port, sec=15):
    t = time.time()
    while time.time() - t < sec:
        with socket.socket() as s:
            if s.connect_ex(("127.0.0.1", port)) == 0:
                return True
        time.sleep(0.2)
    return False


def main():
    procs = []
    prof = tempfile.mkdtemp(prefix="edge-e2e-")
    try:
        # python -S 可复验只有标准库的共享测试环境。
        flags = ["-S"] if sys.flags.no_site else []
        procs.append(subprocess.Popen([sys.executable, *flags, str(HERE / "serve.py"), "8765", "8766"]))
        if not wait_port(8766):
            sys.exit("本机测试中枢没起来")
        procs.append(subprocess.Popen([EDGE, "--headless=new", "--remote-debugging-port=9333", f"--user-data-dir={prof}",
                                       "--no-first-run", "--disable-extensions", "about:blank"],
                                      stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL))
        if not wait_port(9333):
            sys.exit("Edge 没起来")
        time.sleep(1)
        return subprocess.call(["node", str(HERE / "run.mjs")], env=os.environ)
    finally:
        for p in reversed(procs):
            p.terminate()
            try:
                p.wait(10)
            except subprocess.TimeoutExpired:
                p.kill()
        time.sleep(1)
        shutil.rmtree(prof, ignore_errors=True)


if __name__ == "__main__":
    sys.exit(main())
