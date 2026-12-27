"""Run independent SymHost services in one isolated network namespace."""
import json
import os
import re
import signal
import socket
import subprocess
import sys
import time
from pathlib import Path

APP = Path("/app/ai-town")
STATE = Path("/state")
CONFIG = Path("/config")
stopping = False

def stop(*_):
    global stopping
    stopping = True

def main():
    signal.signal(signal.SIGTERM, stop)
    signal.signal(signal.SIGINT, stop)
    for name in ("gateway", "projects", "cache", "review"):
        (STATE / name).mkdir(mode=0o700, parents=True, exist_ok=True)
    if not (STATE / "gateway/password.txt").is_file():
        raise RuntimeError("Run configure.py init first; gateway password must be provisioned")
    specs = json.loads((CONFIG / "tunnels.json").read_text())
    used = set()
    for tunnel in specs:
        alias, port = tunnel["alias"], tunnel["local_port"]
        if not re.fullmatch(r"symhost-[a-z0-9-]{1,48}", alias) or not isinstance(port, int) or not 20000 <= port <= 29999 or port in used:
            raise ValueError("Invalid or duplicate tunnel configuration")
        remote = tunnel.get("remote_port", 18801)
        if not isinstance(remote, int) or not 1 <= remote <= 65535:
            raise ValueError("Invalid remote telemetry port")
        used.add(port)
    commands = {
        "dispatch": [sys.executable, str(APP/"dispatch/hub.py"), "--config", str(CONFIG/"dispatch.json"), "--state", str(STATE/"dispatch.json"), "--port", "8805"],
        "fleet": [sys.executable, str(APP/"fleet/fleet_server.py"), "8800"],
        "console": [sys.executable, str(APP/"web-console/server.py"), "8880"],
        "gateway": ["node", str(APP/"gateway/gate.mjs")],
    }
    children, tunnels = {}, {}
    try:
        for name, argv in commands.items():
            children[name] = subprocess.Popen(argv, cwd=APP)
        while not stopping:
            for name, proc in children.items():
                if proc.poll() is not None:
                    raise RuntimeError(f"{name} exited ({proc.returncode}); restarting stack")
            for spec in specs:
                alias, port = spec["alias"], spec["local_port"]
                proc, next_attempt = tunnels.get(alias, (None, 0))
                if proc is not None and proc.poll() is None:
                    continue
                if time.monotonic() < next_attempt:
                    continue
                argv = ["ssh", "-N", "-T", "-o", "BatchMode=yes", "-o", "StrictHostKeyChecking=yes",
                        "-o", "ExitOnForwardFailure=yes", "-o", "ConnectTimeout=10",
                        "-o", "ServerAliveInterval=15", "-o", "ServerAliveCountMax=2",
                        "-L", f"127.0.0.1:{port}:127.0.0.1:{spec['remote_port']}", "--", alias]
                tunnels[alias] = (subprocess.Popen(argv), time.monotonic()+30)
            time.sleep(1)
    finally:
        processes = list(children.values()) + [p for p, _ in tunnels.values() if p]
        for proc in processes:
            if proc.poll() is None:
                proc.terminate()
        deadline = time.monotonic()+12
        for proc in processes:
            try:
                proc.wait(timeout=max(0, deadline-time.monotonic()))
            except subprocess.TimeoutExpired:
                proc.kill()
                proc.wait()

if __name__ == "__main__":
    main()
