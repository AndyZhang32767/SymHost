"""Verify each private service, as well as the authenticated gateway boundary."""
import json
import urllib.error
import urllib.request

opener = urllib.request.build_opener(urllib.request.ProxyHandler({}))

def get(port, path):
    with opener.open(f"http://127.0.0.1:{port}{path}", timeout=1.5) as response:
        return json.load(response)

assert get(8805, "/api/public/status")["hub_mode"] == "external"
assert "machines" in get(8800, "/api/fleet")
assert "v" in get(8880, "/version")
try:
    get(8886, "/api/dispatch/state")
except urllib.error.HTTPError as exc:
    assert exc.code == 401
else:
    raise RuntimeError("Gateway permits unauthenticated dispatch access")
