#!/usr/bin/env python3
"""Loopback-only SymHost dispatch hub. Agent commands are trusted operator config."""
import argparse
import copy
import datetime as dt
import json
import os
import re
import subprocess
import tempfile
import threading
import time
import uuid
import urllib.request
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

HIGH_RISK = {"publish", "live_service", "delete", "spend"}
MAX_BODY = 256 * 1024
MAX_OUTPUT = 64 * 1024


def now():
    return dt.datetime.now(dt.timezone.utc).isoformat()


class HubError(Exception):
    def __init__(self, message, code=400):
        super().__init__(message)
        self.code = code


class Hub:
    def __init__(self, config, state_path):
        self.config = config
        self.path = Path(state_path)
        self.lock = threading.RLock()
        self.processes = {}
        self.nodes = {}
        self.health = {}
        for node in config["nodes"]:
            key = node["id"]
            if key in {"auto"} or key in self.nodes or not re.fullmatch(r"[\w.-]+", key):
                raise ValueError("Invalid or duplicate node ID")
            if node.get("transport", "local") not in {"local", "ssh"}:
                raise ValueError("Unknown transport")
            if node.get("transport") == "ssh":
                if not re.fullmatch(r"[\w][\w.@-]*", node["ssh_host"]):
                    raise ValueError("Invalid SSH alias")
            for kind, runner in node["runners"].items():
                if node.get("transport") == "ssh":
                    if not isinstance(runner.get("remote_command"), str) or not runner["remote_command"].strip():
                        raise ValueError("SSH runner requires a fixed remote_command")
                elif not isinstance(runner.get("argv"), list) or not runner["argv"] or not all(isinstance(a, str) and a for a in runner["argv"]):
                    raise ValueError("Local runner requires nonempty argv")
                if not 1 <= int(runner.get("timeout", 3600)) <= 86400:
                    raise ValueError("Invalid runner timeout")
            port = node.get("health_port")
            if port is not None and (not isinstance(port, int) or not 20000 <= port <= 29999):
                raise ValueError("Invalid loopback health port")
            self.nodes[key] = node
        self.kinds = {k["id"]: k for k in config["kinds"]}
        self.state = json.loads(self.path.read_text()) if self.path.exists() else {
            "jobs": [], "reports": {}, "next_id": 1, "paused": False, "disabled": []
        }
        # Do not claim success for jobs interrupted by process restart.
        for r in self.state["reports"].values():
            if r["status"] == "running":
                r.update(status="failed", finished_at=now(), error="Hub restarted; remote state unknown", text="Execution interrupted; verify target host before retrying.")
        self.save()
        if any(n.get("health_port") for n in self.nodes.values()):
            threading.Thread(target=self.health_loop, daemon=True).start()

    def health_loop(self):
        opener = urllib.request.build_opener(urllib.request.ProxyHandler({}))
        while True:
            for key, node in self.nodes.items():
                port = node.get("health_port")
                if port is None:
                    continue
                healthy = False
                try:
                    with opener.open(f"http://127.0.0.1:{port}/api/agent", timeout=1) as response:
                        data = json.loads(response.read(65536))
                    healthy = data.get("profile") == key and abs(time.time()-float(data.get("t",0))) < 25
                except (OSError, ValueError, TypeError, AttributeError):
                    pass
                with self.lock:
                    self.health[key] = (healthy, time.monotonic())
            time.sleep(5)

    def health_status(self, key, node):
        if node.get("transport","local") == "local":
            return "local"
        if node.get("health_port") is None:
            return "unverified"
        alive, checked = self.health.get(key,(False,0))
        if time.monotonic()-checked > 20:
            return "unverified"
        return "online" if alive else "offline"

    def save(self):
        self.path.parent.mkdir(parents=True, exist_ok=True)
        fd, name = tempfile.mkstemp(dir=self.path.parent)
        try:
            with os.fdopen(fd, "w") as f:
                json.dump(self.state, f, ensure_ascii=False)
            os.replace(name, self.path)
        finally:
            if os.path.exists(name):
                os.unlink(name)

    def enabled(self, typ, key):
        return [typ, key] not in self.state["disabled"]

    def snapshot(self, public=False):
        with self.lock:
            reports = list(self.state["reports"].values())
            running = [r for r in reports if r["status"] == "running"]
            finished = [r for r in reversed(reports) if r["status"] != "running"]
            machines = []
            for key, node in self.nodes.items():
                health = self.health_status(key, node)
                machines.append({"id":key,"name":node.get("name",key),"note":node.get("note",node.get("transport","local")),
                                 "enabled":self.enabled("machine",key),"connected":health in ("online","local"),
                                 "online":health in ("online","local"),"health":health,
                                 "agents":list(node["runners"])})
            kinds = [dict(k, enabled=self.enabled("kind", key), available=any(key in n["runners"] for n in self.nodes.values())) for key,k in self.kinds.items()]
            jobs = self.state["jobs"]
            today = now()[:10]
            result = {"version": 1, "updated_at": now(), "hub_mode": "external", "paused": self.state["paused"],
                      "hub_state": "paused" if self.state["paused"] else "running",
                      "headline": f"{len(running)} running · {len(jobs)} queued/awaiting approval",
                      "machines": machines, "accounts": [], "running": [{k:v for k,v in r.items() if k != "text"} for r in running],
                      "queue": {"queued": sum(j["status"]=="queued" for j in jobs), "awaiting_approval": sum(j["status"]=="awaiting_approval" for j in jobs)},
                      "today": {"date": today, "dispatched": sum(r["started_at"].startswith(today) for r in reports), "done": sum(r["status"]=="done" and (r.get("finished_at") or "").startswith(today) for r in reports), "cost": 0}}
            if not public:
                result.update(jobs=jobs, kinds=kinds, reports=[{k:v for k,v in r.items() if k != "text"} for r in finished[:20]], usage={"accounts": [], "tokens": {"generated_at": now(), "days": []}})
            return copy.deepcopy(result)

    def enqueue(self, body):
        kind = body.get("kind", "general")
        if not isinstance(kind, str) or kind not in self.kinds or not self.enabled("kind", kind):
            raise HubError("Unknown or disabled job kind")
        prompt = body.get("prompt", "")
        if not isinstance(prompt, str) or not prompt.strip() or len(prompt.encode()) > MAX_BODY:
            raise HubError("Missing or oversized prompt")
        target = body.get("target", "auto")
        if not isinstance(target, str) or (target != "auto" and target not in self.nodes):
            raise HubError("Unknown target")
        risk = "approval" if kind in HIGH_RISK or self.kinds[kind].get("risk") == "approval" or body.get("risk") == "approval" or body.get("require_approval") is True else "auto"
        job = {"id": self.state["next_id"], "kind": kind, "kind_name": self.kinds[kind].get("name", kind), "title": str(body.get("title") or prompt[:48])[:200],
               "prompt": prompt, "target": target, "risk": risk, "approved": False, "status": "awaiting_approval" if risk == "approval" else "queued", "created_at": now(), "run_id": None}
        self.state["next_id"] += 1
        self.state["jobs"].append(job)
        self.save()
        if body.get("dispatch_now") is True and risk == "auto":
            try:
                return self.dispatch(job)
            except HubError as e:
                return {"ok": True, "id": job["id"], "status": "queued", "dispatched": False, "message": str(e)}
        return {"ok": True, "id": job["id"], "status": job["status"], "message": "Job queued" if risk == "auto" else "Awaiting human approval"}

    def dispatch(self, job):
        if self.state["paused"]:
            raise HubError("Dispatch paused", 409)
        if not self.enabled("kind", job["kind"]):
            raise HubError("Job kind disabled", 409)
        if job["risk"] == "approval" and not job["approved"]:
            raise HubError("Human approval required")
        # High-risk commands remain manual even after approval.
        if job["risk"] == "approval":
            raise HubError("Approval recorded; high-risk execution is manual", 409)
        busy = {r["machine"] for r in self.state["reports"].values() if r["status"] == "running" or r["run_id"] in self.processes}
        candidates = [n for key,n in self.nodes.items() if key not in busy and self.enabled("machine", key) and job["kind"] in n["runners"] and job["target"] in ("auto", key)]
        if job["target"] == "auto":
            candidates = [n for n in candidates if self.health_status(n["id"], n) in ("online","local") or not n.get("health_port")]
        if not candidates:
            raise HubError("No eligible idle worker; job retained", 409)
        node = candidates[0]
        runner = node["runners"][job["kind"]]
        remote = node.get("transport") == "ssh"
        argv = ["ssh", "-o", "BatchMode=yes", "-o", "StrictHostKeyChecking=yes", "-o", "ConnectTimeout=10", "--", node["ssh_host"], runner["remote_command"]] if remote else runner["argv"]
        cwd = None if remote else str(Path(runner.get("cwd", ".")).expanduser().resolve())
        run_id = "run-" + uuid.uuid4().hex
        report = {k:job[k] for k in ("title","kind","kind_name")}
        report.update(id=run_id, run_id=run_id, job_id=job["id"], machine=node["id"], machine_name=node.get("name", node["id"]), status="running", started_at=now(), finished_at=None, duration_s=0, cost_usd=0, error=None, text="", images=[])
        self.state["reports"][run_id] = report
        self.state["jobs"].remove(job)
        self.save()
        threading.Thread(target=self.execute, args=(report, argv, cwd, job["prompt"], int(runner.get("timeout",3600)), remote), daemon=True).start()
        return {"ok": True, "id": job["id"], "run_id": run_id, "status": "running", "dispatched": True, "message": "Runner started on " + node["id"]}

    def execute(self, report, argv, cwd, prompt, timeout, remote):
        rid = report["run_id"]
        start = time.monotonic()
        error = None
        output = b""
        code = -1
        proc = None
        try:
            with tempfile.TemporaryFile() as log:
                with self.lock:
                    if report["status"] != "running":
                        return
                    proc = subprocess.Popen(argv, cwd=cwd, stdin=subprocess.PIPE, stdout=log, stderr=subprocess.STDOUT)
                    self.processes[rid] = proc
                try:
                    proc.communicate(prompt.encode("utf-8"), timeout=timeout)
                    code = proc.returncode
                except subprocess.TimeoutExpired:
                    proc.kill()
                    proc.communicate()
                    error = "Timed out; remote process may still be running" if remote else "Timed out"
                log.seek(0)
                output = log.read(MAX_OUTPUT)
        except (OSError, ValueError) as e:
            error = "Runner could not execute: " + type(e).__name__
        finally:
            with self.lock:
                self.processes.pop(rid, None)
                if report["status"] != "running":
                    return
                ok = code == 0 and error is None
                # Avoid logging arbitrary CLI output in the unauthenticated dashboard status.
                report.update(status="done" if ok else "failed", finished_at=now(), duration_s=round(time.monotonic()-start,2),
                              error=None if ok else error or f"Runner exit code {code}", text=output.decode("utf-8", errors="replace"))
                self.save()

    def handle(self, method, path, body):
        with self.lock:
            if method == "GET":
                if path in ("/api/state", "/api/public/status", "/api/usage"):
                    state = self.snapshot(path == "/api/public/status")
                    return state["usage"] if path == "/api/usage" else state
                if path.startswith("/api/reports/"):
                    report = self.state["reports"].get(path.rsplit("/",1)[1])
                    if not report:
                        raise HubError("Unknown report",404)
                    return dict(report, ok=True)
            elif method == "POST":
                if path == "/api/jobs":
                    return self.enqueue(body)
                if path in ("/api/pause","/api/resume"):
                    self.state["paused"] = path.endswith("pause")
                elif path == "/api/drain":
                    count = len(self.state["jobs"])
                    self.state["jobs"].clear()
                    self.save()
                    return {"ok":True,"cleared":count}
                elif path == "/api/toggle":
                    typ, key = body.get("type"), body.get("id")
                    if typ not in ("machine","kind") or key not in (self.nodes if typ=="machine" else self.kinds) or not isinstance(body.get("enabled"),bool):
                        raise HubError("Invalid toggle")
                    entry = [typ,key]
                    if entry in self.state["disabled"]:
                        self.state["disabled"].remove(entry)
                    if not body["enabled"]:
                        self.state["disabled"].append(entry)
                elif (m := re.fullmatch(r"/api/jobs/(\d+)/(dispatch|approve|reject|remove)", path)):
                    job = next((j for j in self.state["jobs"] if j["id"] == int(m[1])),None)
                    if not job:
                        raise HubError("Unknown job",404)
                    if m[2] == "dispatch":
                        return self.dispatch(job)
                    if m[2] == "approve":
                        if job["status"] != "awaiting_approval":
                            raise HubError("Not awaiting approval",409)
                        job.update(approved=True, status="queued")
                        self.save()
                        return {"ok":True,"id":job["id"],"status":"queued","approved":True}
                    self.state["jobs"].remove(job)
                elif (m := re.fullmatch(r"/api/runs/([\w-]+)/stop",path)):
                    report = self.state["reports"].get(m[1])
                    if not report:
                        raise HubError("Unknown run",404)
                    if report["status"] == "running":
                        proc = self.processes.get(m[1])
                        if proc:
                            proc.terminate()
                        report.update(status="stopped", finished_at=now(), error="Local runner cancelled; remote child state unverified", text="Cancellation requested. Verify remote host if using SSH.")
                    self.save()
                    return {"ok":True,"run_id":m[1],"status":report["status"]}
                else:
                    raise HubError("Unknown endpoint",404)
                self.save()
                return {"ok":True}
            raise HubError("Unknown endpoint",404)


def serve(hub, port):
    class Handler(BaseHTTPRequestHandler):
        def request(self):
            try:
                if self.headers.get("Origin") or self.headers.get("Sec-Fetch-Site") == "cross-site":
                    raise HubError("Browser requests must use authenticated SymHost gateway",403)
                if self.command == "POST" and self.headers.get_content_type() != "application/json":
                    raise HubError("Expected application/json",415)
                size = int(self.headers.get("Content-Length", "0"))
                if not 0 <= size <= MAX_BODY:
                    raise HubError("Body too large",413)
                payload = json.loads(self.rfile.read(size)) if size else {}
                if not isinstance(payload,dict):
                    raise HubError("Expected JSON object")
                result = hub.handle(self.command,self.path.split("?",1)[0],payload)
                code = 200
            except (ValueError, TypeError, KeyError):
                code, result = 400, {"ok":False,"error":"Invalid request"}
            except HubError as e:
                code, result = e.code, {"ok":False,"error":str(e)}
            raw = json.dumps(result,ensure_ascii=False).encode()
            self.send_response(code)
            self.send_header("Content-Type","application/json; charset=utf-8")
            self.send_header("Content-Length",str(len(raw)))
            self.end_headers()
            self.wfile.write(raw)
        do_GET = do_POST = request
    return ThreadingHTTPServer(("127.0.0.1",port),Handler)


def main():
    p = argparse.ArgumentParser()
    p.add_argument("--config",required=True)
    p.add_argument("--state",default="~/.config/aitown-gate/external-dispatch.json")
    p.add_argument("--port",type=int,default=8805)
    a = p.parse_args()
    hub = Hub(json.loads(Path(a.config).read_text()),Path(a.state).expanduser())
    server = serve(hub,a.port)
    print(f"Dispatch hub on http://127.0.0.1:{server.server_port}",flush=True)
    server.serve_forever()


if __name__ == "__main__":
    main()
