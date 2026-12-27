import argparse
import json
import os
import tempfile
import unittest
from pathlib import Path
from configure import init, enroll, read

class TestConfig(unittest.TestCase):
    def setUp(self):
        self.t = tempfile.TemporaryDirectory()
        self.root = Path(self.t.name)
        init(self.root)
        self.runtime = self.root/"runtime"
        (self.runtime/"ssh/id_test").write_text("test fixture; not a key")
        self.args = argparse.Namespace(id="windows-gpu",host="192.168.50.2",user="symhost",
            identity="id_test",command="codex exec -",name="GPU Workstation",kind="gpu",
            agent="codex",ssh_port=22,probe_port=18801,tunnel_port=20001,timeout=3600,replace=False)
    def tearDown(self):
        self.t.cleanup()
    def test_reinit_preserves_state(self):
        password=(self.runtime/"state/gateway/password.txt").read_text()
        init(self.root)
        self.assertEqual(password,(self.runtime/"state/gateway/password.txt").read_text())
        self.assertEqual(os.stat(self.runtime/"state/gateway/password.txt").st_mode&0o777,0o600)
    def test_register_and_add_agent(self):
        enroll(self.root,self.args)
        self.args.agent="claude"
        self.args.command="claude -p"
        enroll(self.root,self.args)
        cfg=read(self.runtime/"config/dispatch.json")
        self.assertEqual(set(cfg["nodes"][0]["runners"]),{"codex","claude"})
        self.assertEqual(cfg["nodes"][0]["health_port"],20001)
        self.assertEqual(len(read(self.runtime/"config/tunnels.json")),1)
        self.assertEqual(read(self.runtime/"config/hosts.json")["hosts"][-1]["agent_port"],20001)
        self.assertIn("StrictHostKeyChecking yes",(self.runtime/"ssh/config").read_text())
    def test_bad_host_and_duplicate_port(self):
        self.args.host="host\nProxyCommand unsafe"
        with self.assertRaises(ValueError): enroll(self.root,self.args)
        self.args.host="192.168.50.2"
        enroll(self.root,self.args)
        self.args.id="mac"
        with self.assertRaises(ValueError): enroll(self.root,self.args)
    def test_duplicate_runner_requires_replace(self):
        enroll(self.root,self.args)
        with self.assertRaises(ValueError): enroll(self.root,self.args)
        self.args.replace=True
        enroll(self.root,self.args)

if __name__=="__main__":
    unittest.main()
