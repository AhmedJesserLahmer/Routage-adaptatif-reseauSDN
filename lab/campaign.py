#!/usr/bin/env python3
"""Campagnes d'évaluation (§8) : scénarios E0 à E4 × stratégies S1 (hop), S2 (perf), S3 (risk).

Exemples :
  python3 campaign.py --scenario E2 --strategy risk
  python3 campaign.py --scenario all --strategy all --reps 3
Chaque exécution produit /results/raw/<scénario>_<stratégie>_<rep>.json.

Sécurité : tout le trafic (y compris le flooding) reste confiné au réseau émulé
10.11.0.0/24 ; aucun hôte Mininet n'a de route vers l'extérieur.
"""
import argparse
import json
import os
import re
import sys
import threading
import time
import urllib.request

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from mininet.log import setLogLevel  # noqa: E402
from topo import build_net, host_ip  # noqa: E402

API = os.environ.get("API_URL", "http://192.168.11.10:8080/api/v1")
METRICS = os.environ.get("METRICS_URL", "http://192.168.11.10:8000/metrics")
TOKEN = os.environ.get("RISK_API_TOKEN", "changeme-token")
OUT = os.environ.get("RESULTS_DIR", "/results/raw")

SRV = host_ip("srv")
LEGIT = {"h1": ("tcp", 5201, "30M"), "h2": ("udp", 5202, "20M"), "h3": ("tcp", 5203, "30M")}

# Chronologie des scénarios (secondes depuis le début du trafic légitime)
SCENARIOS = {
    "E0": {"duration": 60, "desc": "Nominal"},
    "E1": {"duration": 80, "degrade_at": 20, "desc": "Dégradation Netem +20 ms, 2 % pertes sur s2-s3"},
    "E2": {"duration": 100, "attack": (20, 80), "desc": "Flooding UDP + SYN usurpé depuis a1, a2"},
    "E3": {"duration": 100, "attack": (20, 80), "fail_at": 45, "desc": "E2 + panne du lien s4-s5"},
    "E4": {"duration": 240, "attack": (20, 80), "desc": "E2 puis récupération (décroissance du risque)"},
}


def log(msg):
    print("[%7.2f] %s" % (time.time() % 10000, msg), flush=True)


# --------------------------------------------------------------------- API
def api(path, method="GET", body=None, auth=False, timeout=5):
    data = json.dumps(body).encode() if body is not None else None
    req = urllib.request.Request(API + path, data=data, method=method)
    req.add_header("Content-Type", "application/json")
    if auth:
        req.add_header("Authorization", "Bearer " + TOKEN)
    with urllib.request.urlopen(req, timeout=timeout) as r:
        raw = r.read().decode()
        return json.loads(raw) if raw else None


def of_bytes():
    """Octets OpenFlow cumulés (exporter Prometheus)."""
    try:
        with urllib.request.urlopen(METRICS, timeout=5) as r:
            text = r.read().decode()
        total = 0.0
        for m in re.finditer(r'^of_bytes_total\{direction="(in|out)"\} ([0-9.e+]+)$', text, re.M):
            total += float(m.group(2))
        msgs = sum(float(m.group(1)) for m in re.finditer(r'^of_messages_total\{[^}]*\} ([0-9.e+]+)$', text, re.M))
        return total, msgs
    except Exception:
        return None, None


def wait_topology(timeout=60):
    t0 = time.time()
    while time.time() - t0 < timeout:
        try:
            h = api("/health")
            if h["switches"] == 6 and h["links"] >= 14:
                return h
        except Exception:
            pass
        time.sleep(1)
    raise RuntimeError("topologie non découverte")


# ------------------------------------------------------------------ poller
class Poller(threading.Thread):
    """Relève toutes les secondes : risque des nœuds/liens et chemin des flux légitimes."""

    def __init__(self, t0):
        super().__init__(daemon=True)
        self.t0 = t0
        self.samples = []
        self.stop_ev = threading.Event()

    def run(self):
        while not self.stop_ev.is_set():
            t = time.time()
            try:
                links = api("/links")["links"]
                flows = api("/flows")["flows"]
                nodes = {}
                for l in links:
                    nodes[l["src"]] = max(nodes.get(l["src"], 0.0), l["risk_link"])
                topo = api("/topology")
                node_risk = {s["name"]: s["risk"] for s in topo["switches"]}
                paths = {f["id"]: f["path"]["label"] for f in flows
                         if f["ip_src"] in (host_ip("h1"), host_ip("h2"), host_ip("h3"))}
                self.samples.append({
                    "t": round(t - self.t0, 3), "node_risk": node_risk,
                    "links": {l["id"]: {"risk": l["risk"], "cost": l["cost"], "delay": l["delay_ms"],
                                        "loss": l["loss"], "avail": l["avail_mbps"]} for l in links},
                    "paths": paths})
            except Exception as exc:
                self.samples.append({"t": round(t - self.t0, 3), "error": str(exc)})
            self.stop_ev.wait(max(0.0, 1.0 - (time.time() - t)))

    def stop(self):
        self.stop_ev.set()
        self.join(timeout=5)


# ----------------------------------------------------------------- mesures
IPERF_LINE = re.compile(
    r"^(\d+) \[\s*\d+\]\s+([\d.]+)-([\d.]+)\s+sec\s+[\d.]+\s+\w?Bytes\s+([\d.]+)\s+(\w)bits/sec"
    r"(?:\s+([\d.]+) ms\s+(\d+)/(\d+)\s+\(([\d.e+-]+)%\))?")
UNIT = {"K": 1e-3, "M": 1.0, "G": 1e3}


def parse_iperf_server(path, t0):
    """Intervalles d'1 s du serveur iperf3 : débit reçu (Mbit/s), pertes et gigue (UDP)."""
    ivs = []
    try:
        lines = open(path).read().splitlines()
    except FileNotFoundError:
        return {"intervals": [], "error": "missing"}
    for line in lines:
        m = IPERF_LINE.match(line.strip())
        if not m:
            continue
        start, end = float(m.group(2)), float(m.group(3))
        if end - start > 1.5:
            continue  # ligne de synthèse finale
        ts = float(m.group(1))
        mbps = float(m.group(4)) * UNIT.get(m.group(5), 1e-6)
        rec = {"t": round(ts - t0 - (end - start), 2), "mbps": mbps, "lost_pct": None, "jitter_ms": None}
        if m.group(6):
            rec.update(jitter_ms=float(m.group(6)), lost_pct=float(m.group(9)))
        ivs.append(rec)
    return {"intervals": ivs, "error": None if ivs else "no intervals"}


def parse_ping(path):
    rtts = []
    try:
        for line in open(path):
            m = re.search(r"\[(\d+\.\d+)\].*icmp_seq=(\d+).*time=([\d.]+)", line)
            if m:
                rtts.append({"ts": float(m.group(1)), "seq": int(m.group(2)), "rtt": float(m.group(3))})
    except FileNotFoundError:
        pass
    return rtts


def parse_http(path):
    out = []
    try:
        for line in open(path):
            p = line.split()
            if len(p) == 2:
                out.append({"ts": float(p[0]), "ok": p[1] == "200"})
    except FileNotFoundError:
        pass
    return out


# ----------------------------------------------------------------- scénario
def run_once(scenario, strategy, rep, outdir=OUT, keep_cli=False):
    sc = SCENARIOS[scenario]
    dur = sc["duration"]
    tmp = "/tmp/run_%s_%s_%d" % (scenario, strategy, rep)
    os.makedirs(tmp, exist_ok=True)
    os.system("rm -f %s/*" % tmp)
    log("=== %s (%s) – stratégie %s – répétition %d" % (scenario, sc["desc"], strategy, rep))
    api("/strategy", "PUT", {"strategy": strategy}, auth=True)
    net = build_net()
    net.start()
    result = {"scenario": scenario, "strategy": strategy, "rep": rep, "desc": sc["desc"],
              "duration": dur, "events": {}}
    poller = None
    try:
        for h in net.hosts:
            h.cmd("sysctl -qw net.ipv6.conf.all.disable_ipv6=1")
        wait_topology()
        api("/reset", "POST", {}, auth=True)
        time.sleep(4)  # mesures de délai et lignes de base initiales
        srv = net["srv"]
        for name, (proto, port, _) in LEGIT.items():
            # journal côté serveur, horodaté et vidé à chaque intervalle (débit reçu, pertes UDP)
            srv.cmd("iperf3 -s -1 -p %d -i 1 --forceflush --timestamps='%%s ' > %s/srv_%s.txt 2>&1 &"
                    % (port, tmp, name))
        srv.cmd("cd /tmp && python3 -m http.server 80 >/dev/null 2>&1 &")
        for name in ("h1", "h2", "h3", "a1", "a2", "web2"):
            net[name].cmd("ping -c 1 -W 2 %s" % SRV)
        time.sleep(3)
        ob0, om0 = of_bytes()
        t0 = time.time()
        result["t0"] = t0
        poller = Poller(t0)
        poller.start()
        # trafic légitime
        for name, (proto, port, rate) in LEGIT.items():
            u = "-u" if proto == "udp" else ""
            net[name].cmd("iperf3 -c %s -p %d %s -b %s -t %d -i 1 > %s/cli_%s.txt 2>&1 &"
                          % (SRV, port, u, rate, dur, tmp, name))
        net["h1"].cmd("ping -D -i 0.2 -W 1 -w %d %s > %s/ping_h1.txt 2>&1 &" % (dur, SRV, tmp))
        net["h2"].cmd("(end=$(( $(date +%%s) + %d )); while [ $(date +%%s) -lt $end ]; do "
                      "c=$(curl -s -o /dev/null -m 1 -w '%%{http_code}' http://%s/); "
                      "echo \"$(date +%%s.%%N) $c\"; sleep 0.5; done) > %s/http_h2.txt 2>&1 &"
                      % (dur, SRV, tmp))
        # chronologie des événements
        events = []
        if "degrade_at" in sc:
            events.append((sc["degrade_at"], "degrade"))
        if "attack" in sc:
            events.append((sc["attack"][0], "attack_start"))
            events.append((sc["attack"][1], "attack_stop"))
        if "fail_at" in sc:
            events.append((sc["fail_at"], "link_fail"))
        for at, ev in sorted(events):
            while time.time() - t0 < at:
                time.sleep(0.05)
            result["events"][ev] = round(time.time() - t0, 3)
            log("%s à t=%.1f s" % (ev, time.time() - t0))
            if ev == "degrade":
                link = net.linksBetween(net["s2"], net["s3"])[0]
                for intf in (link.intf1, link.intf2):
                    intf.config(bw=100, delay="25ms", loss=2, max_queue_size=200)
            elif ev == "attack_start":
                # flooding volumétrique UDP borné (~80 Mbit/s) depuis a1
                net["a1"].cmd("hping3 --udp -p 9 -d 1000 -i u100 %s > /dev/null 2>&1 &" % SRV)
                # SYN flood à sources usurpées (1000 paquets/s) depuis a2
                net["a2"].cmd("hping3 -S -p 80 --rand-source -i u1000 %s > /dev/null 2>&1 &" % SRV)
            elif ev == "attack_stop":
                for a in ("a1", "a2"):
                    net[a].cmd("pkill -INT hping3")
            elif ev == "link_fail":
                net.configLinkStatus("s4", "s5", "down")
        while time.time() - t0 < dur + 2:
            time.sleep(0.2)
        time.sleep(3)  # fin des clients iperf3
        ob1, om1 = of_bytes()
        poller.stop()
        result["of_bytes"] = None if ob0 is None else ob1 - ob0
        result["of_messages"] = None if om0 is None else om1 - om0
        result["iperf"] = {n: parse_iperf_server("%s/srv_%s.txt" % (tmp, n), t0) for n in LEGIT}
        result["ping"] = parse_ping("%s/ping_h1.txt" % tmp)
        result["http"] = parse_http("%s/http_h2.txt" % tmp)
        result["timeline"] = poller.samples
        result["decisions"] = api("/decisions?since=%f" % t0)["decisions"]
        result["params"] = api("/params")
    finally:
        if poller is not None and poller.is_alive():
            poller.stop()
        for h in net.hosts:
            h.cmd("pkill -9 hping3; pkill -9 iperf3; pkill -9 -f http.server; pkill -9 curl")
        net.stop()
    os.makedirs(outdir, exist_ok=True)
    path = os.path.join(outdir, "%s_%s_%d.json" % (scenario, strategy, rep))
    with open(path, "w") as fh:
        json.dump(result, fh)
    log("résultat écrit : %s" % path)
    return result


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--scenario", default="E2", help="E0..E4 ou all")
    ap.add_argument("--strategy", default="risk", help="hop, perf, risk ou all")
    ap.add_argument("--reps", type=int, default=1)
    ap.add_argument("--start-rep", type=int, default=1)
    ap.add_argument("--out", default=OUT)
    args = ap.parse_args()
    setLogLevel("warning")
    scs = list(SCENARIOS) if args.scenario == "all" else args.scenario.split(",")
    sts = ["hop", "perf", "risk"] if args.strategy == "all" else args.strategy.split(",")
    for rep in range(args.start_rep, args.start_rep + args.reps):
        for sc in scs:
            for st in sts:
                path = os.path.join(args.out, "%s_%s_%d.json" % (sc, st, rep))
                if os.path.exists(path):
                    log("déjà fait : %s" % path)
                    continue
                for attempt in range(2):
                    try:
                        run_once(sc, st, rep, args.out)
                        break
                    except Exception as exc:
                        log("échec (%s), nouvelle tentative" % exc)
                        os.system("mn -c >/dev/null 2>&1")
    api("/strategy", "PUT", {"strategy": "risk"}, auth=True)


if __name__ == "__main__":
    main()
