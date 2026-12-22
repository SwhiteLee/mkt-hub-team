"""在本机用模拟人员验收通知管理；只允许访问通知页和它的接口。"""
import argparse
import os
import secrets
import tempfile
from pathlib import Path
from unittest.mock import Mock

import test_hub as base

hubd = base.hubd


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--port", type=int, default=8797)
    args = parser.parse_args()
    address = "127.0.0.7"
    origin = f"http://{address}:{args.port}"
    os.environ["HUB_MAIN_ORIGIN"] = origin
    os.environ["HUB_ADMIN_ORIGIN"] = f"http://localhost:{args.port}"
    base.core.OWNER_ADMIN = "admin@example.test"
    with tempfile.TemporaryDirectory(prefix="hub-notice-preview-") as directory:
        with hubd.Server((address, args.port), Path(directory), base.FakeBole(), dry=True) as server:
            class PreviewHandler(hubd.Handler):
                def send_management_page(self, filename, csrf=None):
                    page = (hubd.HERE / filename).read_text(encoding="utf8")
                    banner = """<aside class="panel" aria-label="本机验收">
                      <strong>本机验收 · 模拟钉钉</strong>
                      <p>以竞品洞察向示例同事陈发起一次请求，可验证暂停和限频。</p>
                      <button type="button" id="trySend">模拟发一条</button>
                      <span role="status" id="tryStatus"></span></aside>"""
                    action = """document.getElementById('trySend').onclick=async function(){
                      this.disabled=true;
                      try {
                        const reply=await api('/preview/send',{method:'POST',headers:{'X-CSRF':csrf}});
                        document.getElementById('tryStatus').textContent=reply.message;
                        if(!document.getElementById('records').hidden)await records();
                      } catch(error) {document.getElementById('tryStatus').textContent=error.message;}
                      finally {this.disabled=false;}
                    };"""
                    page = page.replace('<nav aria-label="通知管理">',banner+'<nav aria-label="通知管理">')
                    self.send(200,page.replace('{{CSRF}}',csrf).replace('</script>',action+'</script>'),"text/html; charset=utf-8")

                def do_POST(self):
                    if self.path != "/preview/send":
                        return super().do_POST()
                    me = self.me()
                    if (self.headers.get("Host") != f"{address}:{args.port}" or
                            self.headers.get("Origin") != origin or not me or
                            not secrets.compare_digest(self.headers.get("X-CSRF",""),me["csrf"])):
                        return self.json({"message":"请从本机验收页操作"},403)
                    return self.json(send("chen"))

                def host_allows(self, path):
                    if self.headers.get("Host") != f"{address}:{args.port}":
                        self.send(403)
                        return False
                    if self.command == "GET" and path in ("/","/admin/"):
                        session = server.sessions.create(base.core.OWNER_ADMIN,"验收管理员")
                        self.redirect("/admin/notices", [("Set-Cookie","hub_sid=" + session + "; HttpOnly; SameSite=Strict; Path=/")])
                        return False
                    if path not in ("/admin/notices","/admin/api/notices"):
                        self.send(404)
                        return False
                    return super().host_allows(path)

            server.RequestHandlerClass = PreviewHandler
            server.state.data["apps"]["demo-calendar"] = {"id":"demo-calendar","name":"活动排期（示例）",
                "stage":"live","owner_slug":"demo","port":9101}
            source = "service:workbench"
            server.ding = Mock(agent_id="example")
            server.ding.userid.return_value = "demo"
            server.ding.snapshot = ({name+"@example.test": {"name":label,"job_number":number} for name,label,number in (
                ("chen","示例同事陈","DEMO-01"),("lin","示例同事林","DEMO-02"),("zhou","示例同事周","DEMO-03"))},{},0)
            server.ding_mode = "on"
            def send(person):
                return server.notify([person+"@example.test"],"报告生成提醒","示例正文","/insight/",wait=True,source=source)
            send("chen")
            server.notice_audit.change(source,"off","on",base.core.OWNER_ADMIN)
            for result in [True]*5 + [True,False,OSError()]:
                server.ding.send_card.side_effect = [result]
                person = "lin" if result is True else "zhou"
                send(person)
            server.ding.send_card.side_effect = [True]
            server.notify(["lin@example.test"],"审批提醒","示例正文","/admin/",wait=True)
            server.ding.send_card.side_effect = None
            server.ding.send_card.return_value = True
            print(f"本机模拟验收 {origin}/",flush=True)
            try:
                server.serve_forever()
            finally:
                server.activity.db.close()


if __name__ == "__main__":
    main()
