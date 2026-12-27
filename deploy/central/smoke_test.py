"""Run native Linux service integration using temporary config; no Docker or real AI required."""
import json
import os
import subprocess
import sys
import tempfile
import time
import urllib.error
import urllib.request
from pathlib import Path
from configure import init, read

ROOT=Path(__file__).resolve().parents[2]
def main():
    with tempfile.TemporaryDirectory() as temp:
        root=Path(temp)
        init(root)
        state=root/"runtime/state"; config=root/"runtime/config"
        dispatch=read(config/"dispatch.json")
        dispatch["nodes"]=[{"id":"test-local","name":"Smoke fixture","transport":"local","runners":{"general":{"argv":[sys.executable,"-c","import sys; print(sys.stdin.read())"],"cwd":str(root)}}}]
        (config/"dispatch.json").write_text(json.dumps(dispatch))
        env=dict(os.environ,PORT="8886",TOWN_PORT="8880",HUB_PORT="8805",FLEET_BIND="127.0.0.1",GATE_CONF_DIR=str(state/"gateway"),
                 AITOWN_HOSTS_CONFIG=str(config/"hosts.json"),AITOWN_PROJECTS_DIR=str(state/"projects"),AITOWN_CONSOLE_CACHE=str(state/"cache"),
                 AITOWN_REVIEW_DIR=str(state/"review"),AITOWN_REQUIRE_LOCAL_AUTH="1",AITOWN_NO_AUTO_CONSOLE="1",AITOWN_FORCE_LIVE="1")
        log=root/"stack.log"
        helper="import supervise as s; from pathlib import Path; import sys; s.APP=Path(sys.argv[1]); s.STATE=Path(sys.argv[2]); s.CONFIG=Path(sys.argv[3]); s.main()"
        with log.open("w") as out:
            proc=subprocess.Popen([sys.executable,"-c",helper,str(ROOT/"ai-town"),str(state),str(config)],cwd=ROOT/"deploy/central",env=env,stdout=out,stderr=subprocess.STDOUT)
            opener=urllib.request.build_opener(urllib.request.ProxyHandler({}),urllib.request.HTTPCookieProcessor())
            def req(path,body=None):
                raw=None if body is None else json.dumps(body).encode()
                with opener.open(urllib.request.Request("http://127.0.0.1:8886"+path,data=raw,headers={"Content-Type":"application/json"}),timeout=3) as res:
                    return json.load(res)
            try:
                for _ in range(50):
                    if proc.poll() is not None: raise RuntimeError("Stack exited")
                    try:
                        subprocess.run([sys.executable,str(ROOT/"deploy/central/healthcheck.py")],check=True,stdout=subprocess.DEVNULL,stderr=subprocess.DEVNULL)
                        break
                    except subprocess.CalledProcessError: time.sleep(.4)
                else: raise RuntimeError("Health check did not pass")
                try: req("/api/dispatch/state")
                except urllib.error.HTTPError as e: assert e.code==401
                else: raise RuntimeError("Unauthenticated access")
                req("/login",{"password":(state/"gateway/password.txt").read_text().strip()})
                assert req("/api/dispatch/state")["hub_mode"]=="external"
                m=req("/api/mode")
                assert m["demoMode"] is False
                j=req("/api/dispatch/jobs",{"title":"Smoke","kind":"general","prompt":"central smoke test","target":"test-local","dispatch_now":True})
                assert j.get("dispatched"), j
                for _ in range(50):
                    r=req("/api/dispatch/reports/"+j["run_id"])
                    if r["status"]!="running": break
                    time.sleep(.2)
                assert r["status"]=="done" and "central smoke test" in r["text"],r
                print("PASS: four services, authenticated gateway, live mode, real job execution/report")
            except Exception:
                print(log.read_text()[-5000:],file=sys.stderr)
                raise
            finally:
                proc.terminate()
                proc.wait(timeout=20)
if __name__=="__main__": main()
