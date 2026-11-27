#!/usr/bin/env python3
"""Topologie Mininet du projet (dossier de conception, §4 et annexe A.1).

Six commutateurs OpenFlow 1.3, sept hôtes sur 10.11.0.0/24.
Le chemin court s1-s2-s3 est exposé au trafic des attaquants (s6 -> s2),
le chemin s1-s4-s5-s3 reste sain.

Utilisation directe :  python3 topo.py            (CLI Mininet)
Avec mn :              mn --custom topo.py --topo risktopo --controller remote,...
"""
import os
import sys

from mininet.link import TCLink
from mininet.log import setLogLevel, info
from mininet.net import Mininet
from mininet.node import OVSSwitch, RemoteController
from mininet.topo import Topo

# (a, b, capacité Mbit/s, délai) – figure 4.1
SWITCH_LINKS = [
    (1, 2, 100, "5ms"), (2, 3, 100, "5ms"), (1, 4, 100, "8ms"),
    (4, 5, 100, "8ms"), (5, 3, 100, "8ms"), (2, 5, 50, "10ms"),
    (6, 2, 100, "2ms"),
]

# nom -> (commutateur, suffixe IP) – table 4.1
HOSTS = {
    "h1": (1, 11), "h2": (1, 12), "h3": (4, 13),
    "srv": (3, 100), "web2": (5, 101),
    "a1": (6, 201), "a2": (6, 202),
}


def host_ip(name):
    return "10.11.0.%d" % HOSTS[name][1]


def host_mac(name):
    return "00:00:00:00:00:%02x" % (HOSTS[name][1] % 256)


class RiskTopo(Topo):
    """Topologie à chemins multiples entre la zone clients (s1) et le serveur (s3)."""

    def build(self, max_queue=200):
        s = {i: self.addSwitch("s%d" % i, protocols="OpenFlow13", dpid="%016x" % i)
             for i in range(1, 7)}
        for a, b, bw, d in SWITCH_LINKS:
            self.addLink(s[a], s[b], cls=TCLink, bw=bw, delay=d, max_queue_size=max_queue)
        for name, (sw, suffix) in HOSTS.items():
            h = self.addHost(name, ip="10.11.0.%d/24" % suffix, mac=host_mac(name))
            self.addLink(h, s[sw])


topos = {"risktopo": RiskTopo}


def build_net(controller_ip=None, controller_port=None):
    controller_ip = controller_ip or os.environ.get("CONTROLLER_IP", "192.168.11.10")
    controller_port = int(controller_port or os.environ.get("CONTROLLER_PORT", 6653))
    net = Mininet(topo=RiskTopo(), switch=OVSSwitch, link=TCLink,
                  controller=None, autoSetMacs=False, build=True)
    net.addController("c0", controller=RemoteController, ip=controller_ip, port=controller_port)
    return net


def main():
    setLogLevel("info")
    net = build_net()
    net.start()
    for sw in net.switches:
        # canal de contrôle hors bande, OpenFlow 1.3 uniquement
        sw.cmd("ovs-vsctl set bridge %s protocols=OpenFlow13 fail-mode=secure" % sw.name)
    info("*** Topologie RiskTopo démarrée – contrôleur %s\n" % os.environ.get("CONTROLLER_IP"))
    if "--no-cli" in sys.argv:
        return net
    from mininet.cli import CLI
    CLI(net)
    net.stop()


if __name__ == "__main__":
    main()
