import json
from unittest.mock import patch
import sys
import tempfile
import time
import unittest
from pathlib import Path
from hub import Hub, HubError, serve
import threading
import urllib.request
import urllib.error


class HubTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.path = Path(self.tmp.name) / "state.json"
        self.config = {"kinds":[{"id":"general","name":"General"},{"id":"delete","name":"Delete"}],
            "nodes":[{"id":"local","runners":{"general":{"argv":[sys.executable,"-c","import sys; print(sys.stdin.read())"],"cwd":self.tmp.name}}}]}
        self.hub = Hub(self.config,self.path)

    def tearDown(self):
        self.tmp.cleanup()

    def post(self,path,body=None):
        return self.hub.handle("POST",path,body or {})

    def wait(self,rid):
        for _ in range(200):
            r=self.hub.handle("GET","/api/reports/"+rid,{})
            if r["status"] != "running":
                return r
            time.sleep(.02)
        self.fail("run did not finish")

    def test_actual_execution_and_persistence(self):
        prompt="hello; echo NOT_SHELL"
        j=self.post("/api/jobs",{"prompt":prompt,"target":"local"})
        r=self.post(f"/api/jobs/{j['id']}/dispatch")
        result=self.wait(r["run_id"])
        self.assertEqual(result["status"],"done")
        self.assertEqual(result["text"].strip(),prompt)
        self.assertEqual(Hub(self.config,self.path).snapshot()["today"]["done"],1)

    def test_failure_is_not_success(self):
        self.hub.nodes["local"]["runners"]["general"]["argv"]=[sys.executable,"-c","raise SystemExit(7)"]
        j=self.post("/api/jobs",{"prompt":"fail","dispatch_now":True})
        r=self.wait(j["run_id"])
        self.assertEqual(r["status"],"failed")
        self.assertEqual(self.hub.snapshot()["today"]["done"],0)

    def test_approval_and_unknown_target(self):
        j=self.post("/api/jobs",{"prompt":"delete","kind":"delete"})
        self.assertEqual(j["status"],"awaiting_approval")
        with self.assertRaises(HubError):
            self.post(f"/api/jobs/{j['id']}/dispatch")
        self.post(f"/api/jobs/{j['id']}/approve")
        with self.assertRaises(HubError):
            self.post(f"/api/jobs/{j['id']}/dispatch")
        with self.assertRaises(HubError):
            self.post("/api/jobs",{"prompt":"x","target":"missing"})

    def test_disabled_worker_and_pause_retain_job(self):
        j=self.post("/api/jobs",{"prompt":"x"})
        self.post("/api/toggle",{"type":"machine","id":"local","enabled":False})
        with self.assertRaises(HubError):
            self.post(f"/api/jobs/{j['id']}/dispatch")
        self.assertEqual(len(self.hub.snapshot()["jobs"]),1)
        self.post("/api/pause")
        self.assertTrue(self.hub.snapshot()["paused"])

    def test_automatic_routing_skips_unhealthy_monitored_node(self):
        node=self.hub.nodes["local"]
        node["transport"]="ssh"
        node["health_port"]=20001
        self.hub.health["local"]=(False,time.monotonic())
        j=self.post("/api/jobs",{"prompt":"x","target":"auto"})
        self.assertEqual(self.hub.snapshot()["machines"][0]["health"],"offline")
        with self.assertRaises(HubError):
            self.post(f"/api/jobs/{j['id']}/dispatch")
        self.assertEqual(len(self.hub.snapshot()["jobs"]),1)

    def test_ssh_routing_and_stdin(self):
        # Mock only the SSH transport; launch a real process to capture stdin.
        self.hub.nodes["remote"] = {"id":"remote", "transport":"ssh", "ssh_host":"test-worker",
            "runners":{"general":{"remote_command":"codex exec -"}}}
        import subprocess
        original = subprocess.Popen
        calls = []
        def fake_ssh(argv, **kwargs):
            calls.append(argv)
            return original([sys.executable,"-c","import sys; print(sys.stdin.read())"], **kwargs)
        with patch("hub.subprocess.Popen", side_effect=fake_ssh):
            job = self.post("/api/jobs",{"prompt":"remote text; not a shell command","target":"remote","dispatch_now":True})
            report = self.wait(job["run_id"])
        self.assertEqual(report["machine"],"remote")
        self.assertEqual(report["status"],"done")
        self.assertEqual(report["text"].strip(),"remote text; not a shell command")
        self.assertIn("StrictHostKeyChecking=yes",calls[0])
        self.assertEqual(calls[0][-2:],["test-worker","codex exec -"])
        self.assertNotIn("remote text", " ".join(calls[0]))

    def test_http_api(self):
        server=serve(self.hub,0)
        thread=threading.Thread(target=server.serve_forever,daemon=True)
        thread.start()
        base=f"http://127.0.0.1:{server.server_port}"
        try:
            req=urllib.request.Request(base+"/api/jobs",data=json.dumps({"prompt":"http","dispatch_now":True}).encode(),headers={"Content-Type":"application/json"})
            with urllib.request.urlopen(req) as f:
                r=json.load(f)
            self.assertEqual(self.wait(r["run_id"])["status"],"done")
            with urllib.request.urlopen(base+"/api/public/status") as f:
                self.assertNotIn("jobs",json.load(f))
            req=urllib.request.Request(base+"/api/jobs",data=b'{}',headers={"Content-Type":"application/json","Origin":"https://other.example"})
            with self.assertRaises(urllib.error.HTTPError) as cm:
                urllib.request.urlopen(req)
            self.assertEqual(cm.exception.code,403)
        finally:
            server.shutdown()
            server.server_close()


if __name__=="__main__":
    unittest.main()
