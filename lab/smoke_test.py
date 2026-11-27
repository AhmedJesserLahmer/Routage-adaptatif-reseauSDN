#!/usr/bin/env python3
"""Test de fumée : démarre la topologie, attend la découverte, vérifie la connectivité."""
import json
import os
import sys
import time
import urllib.request

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from mininet.log import setLogLevel  # noqa: E402
from topo import build_net, host_ip  # noqa: E402

API = os.environ.get("API_URL", "http://192.168.11.10:8080/api/v1")


def api(path):
    with urllib.request.urlopen(API + path, timeout=5) as r:
        return json.loads(r.read().decode())


def wait_topology(n_links=14, timeout=60):
    t0 = time.time()
    while time.time() - t0 < timeout:
        try:
            h = api("/health")
            if h["switches"] == 6 and h["links"] >= n_links:
                return h
        except Exception:
            pass
        time.sleep(1)
    raise SystemExit("topologie non découverte : %s" % api("/health"))


def main():
    setLogLevel("warning")
    net = build_net()
    net.start()
    ok = True
    try:
        for h in net.hosts:
            h.cmd("sysctl -qw net.ipv6.conf.all.disable_ipv6=1")
        print("health:", wait_topology())
        pairs = [("h1", "srv"), ("h2", "srv"), ("h3", "srv"), ("h1", "web2"), ("a1", "srv")]
        for a, b in pairs * 2:
            out = net[a].cmd("ping -c 3 -W 2 %s" % host_ip(b))
            loss = [l for l in out.splitlines() if "packet loss" in l]
            print("ping %s -> %s : %s" % (a, b, loss[0] if loss else out[-200:]))
            ok &= bool(loss) and " 100% packet loss" not in loss[0]
        print("flows:", json.dumps(api("/flows")["flows"][:3], indent=1)[:800])
        time.sleep(4)
        for l in api("/links")["links"]:
            print("%-12s d=%6.2fms avail=%6.1f loss=%.3f risk=%.3f cost=%s" % (
                l["id"], l["delay_ms"], l["avail_mbps"], l["loss"], l["risk"], l["cost"]))
    finally:
        net.stop()
    print("SMOKE", "OK" if ok else "ECHEC")
    return 0 if ok else 1


if __name__ == "__main__":
    sys.exit(main())
