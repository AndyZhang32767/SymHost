#!/usr/bin/env python3
"""Create private runtime configuration; enroll explicitly authorized SSH nodes."""
import argparse
import json
import os
import re
import secrets
import tempfile
from pathlib import Path

ROOT = Path(__file__).resolve().parent

def write_private(path, content, uid, gid, mode=0o600):
    path.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
    fd, tmp = tempfile.mkstemp(dir=path.parent)
    try:
        with os.fdopen(fd, "w") as f:
            f.write(content)
        os.chmod(tmp, mode)
        if os.geteuid() == 0:
            os.chown(tmp, uid, gid)
        os.replace(tmp, path)
    finally:
        if os.path.exists(tmp):
            os.unlink(tmp)

def put(path, value, uid, gid):
    write_private(path, json.dumps(value, ensure_ascii=False, indent=2)+"\n", uid, gid)

def read(path):
    return json.loads(path.read_text())

def owner(root):
    cfg = dict(line.split("=",1) for line in (root/".env").read_text().splitlines() if "=" in line)
    return int(cfg["SYMHOST_UID"]), int(cfg["SYMHOST_GID"])

def init(root, port=8886):
    root = Path(root)
    if not 1 <= port <= 65535:
        raise ValueError("Invalid port")
    env = root/".env"
    if env.exists():
        uid,gid=owner(root)
    else:
        uid,gid=(os.getuid(),os.getgid()) if os.getuid()!=0 else (1000,1000)
        write_private(env, f"SYMHOST_UID={uid}\nSYMHOST_GID={gid}\nSYMHOST_PORT={port}\n", os.getuid(),os.getgid())
    r=root/"runtime"
    for d in (r,r/"config",r/"state",r/"state/gateway",r/"ssh",r/"ssh/config.d"):
        d.mkdir(mode=0o700, parents=True, exist_ok=True)
        os.chmod(d,0o700)
        if os.geteuid()==0:
            os.chown(d,uid,gid)
    initial={
        r/"config/hosts.json":{"projects_dir":"/state/projects","fleet_url":"http://127.0.0.1:8800/api/fleet",
            "hub_url":"http://127.0.0.1:8805","hosts":[{"id":"central","name":"Linux Central","kind":"linux","local":True,"host":"127.0.0.1","role":"Central controller (container metrics)"}],"projects":[]},
        r/"config/dispatch.json":{"kinds":[{"id":"codex","name":"Codex","risk":"auto"},{"id":"claude","name":"Claude Code","risk":"auto"},{"id":"gemini","name":"Gemini CLI","risk":"auto"},{"id":"general","name":"General","risk":"auto"}],"nodes":[]},
        r/"config/tunnels.json":[]}
    for p,v in initial.items():
        if not p.exists():
            put(p,v,uid,gid)
    for p,c in {r/"state/gateway/password.txt":secrets.token_urlsafe(32)+"\n",
                r/"ssh/config":"Include ~/.ssh/config.d/*\nHost *\n    BatchMode yes\n    StrictHostKeyChecking yes\n    IdentitiesOnly yes\n",
                r/"ssh/known_hosts":""}.items():
        if not p.exists():
            write_private(p,c,uid,gid)
    print("Central config initialized. Existing configuration/password preserved.")

def enroll(root, args):
    root=Path(root)
    uid,gid=owner(root)
    if not re.fullmatch(r"[a-z0-9-]{1,48}",args.id) or args.id in ("central","local","auto"):
        raise ValueError("Use a unique lowercase node ID")
    if not re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9.:-]{0,252}",args.host) or not re.fullmatch(r"[A-Za-z0-9_.@-]{1,100}",args.user):
        raise ValueError("Invalid SSH host/user")
    if not re.fullmatch(r"[A-Za-z0-9_.-]{1,100}",args.identity) or args.identity in (".",".."):
        raise ValueError("Identity must be a filename within runtime/ssh")
    if not (1<=args.ssh_port<=65535 and 1<=args.probe_port<=65535 and 20000<=args.tunnel_port<=29999):
        raise ValueError("Invalid port")
    if not args.command.strip() or "\n" in args.command or "\r" in args.command:
        raise ValueError("Provide one trusted fixed remote command")
    r=root/"runtime"; cp=r/"config"; alias="symhost-"+args.id
    hosts=read(cp/"hosts.json"); dispatch=read(cp/"dispatch.json"); tunnels=read(cp/"tunnels.json")
    node=next((n for n in dispatch["nodes"] if n["id"]==args.id),None)
    entry=next((h for h in hosts["hosts"] if h["id"]==args.id),None)
    existing_tunnel=next((t for t in tunnels if t["alias"]==alias),None)
    if any(t["local_port"]==args.tunnel_port and t["alias"]!=alias for t in tunnels):
        raise ValueError("Telemetry tunnel port already in use")
    if not (r/"ssh"/args.identity).is_file():
        raise ValueError("SSH private key is missing in runtime/ssh; create a dedicated key first")
    if node and args.agent in node["runners"] and not args.replace:
        raise ValueError("Runner already exists; pass --replace to update")
    if node and not args.replace:
        ssh_conf=(r/"ssh/config.d"/(alias+".conf")).read_text()
        required=[f"HostName {args.host}", f"User {args.user}", f"Port {args.ssh_port}",f"IdentityFile ~/.ssh/{args.identity}"]
        if any(s not in ssh_conf.splitlines() for s in ["    "+q for q in required]) or not existing_tunnel or existing_tunnel["local_port"]!=args.tunnel_port or existing_tunnel["remote_port"]!=args.probe_port or not entry or entry["kind"]!=args.kind:
            raise ValueError("Existing node connection differs; use --replace deliberately")
    if node is None:
        node={"id":args.id,"name":args.name or args.id,"transport":"ssh","ssh_host":alias,"runners":{}}
        dispatch["nodes"].append(node)
    node["health_port"]=args.tunnel_port
    node["runners"][args.agent]={"remote_command":args.command,"timeout":args.timeout}
    host={"id":args.id,"name":args.name or node["name"],"kind":args.kind,"local":False,"ssh":alias,"host":"127.0.0.1","agent_port":args.tunnel_port,"role":"Remote compute worker","standby_when_offline":True}
    hosts["hosts"]=[h for h in hosts["hosts"] if h["id"]!=args.id]+[host]
    tunnels=[t for t in tunnels if t["alias"]!=alias]+[{"alias":alias,"local_port":args.tunnel_port,"remote_port":args.probe_port}]
    text=f"Host {alias}\n    HostName {args.host}\n    User {args.user}\n    Port {args.ssh_port}\n    IdentityFile ~/.ssh/{args.identity}\n"
    write_private(r/"ssh/config.d"/(alias+".conf"),text,uid,gid)
    put(cp/"hosts.json",hosts,uid,gid); put(cp/"dispatch.json",dispatch,uid,gid); put(cp/"tunnels.json",tunnels,uid,gid)
    print(f"Enrolled {args.id}/{args.agent}. Verify host key, then restart central stack.")

def main():
    p=argparse.ArgumentParser()
    sub=p.add_subparsers(dest="action",required=True)
    i=sub.add_parser("init");i.add_argument("--port",type=int,default=8886)
    a=sub.add_parser("add-node")
    for name in ("id","host","user","identity","command"):
        a.add_argument("--"+name,required=True)
    a.add_argument("--name")
    a.add_argument("--kind",choices=["gpu","mac","linux","nas-linux","nas-synology"],required=True)
    a.add_argument("--agent",choices=["codex","claude","gemini","general"],default="codex")
    a.add_argument("--ssh-port",type=int,default=22)
    a.add_argument("--probe-port",type=int,default=18801)
    a.add_argument("--tunnel-port",type=int,required=True)
    a.add_argument("--timeout",type=int,choices=range(1,86401),metavar="1..86400",default=3600)
    a.add_argument("--replace",action="store_true")
    args=p.parse_args()
    if args.action=="init": init(ROOT,args.port)
    else: enroll(ROOT,args)

if __name__=="__main__":
    main()
