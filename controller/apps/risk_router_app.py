"""RiskRouter – application Ryu de routage adaptatif sensible au risque.

Modules internes (§3.4) : Topology Discovery, Stats Collector, Risk Engine,
Path Computer, Flow Manager, Prometheus Exporter, API REST (rest_api.py).

Tables OpenFlow (§6.4) :
  table 0 : LLDP et sondes -> contrôleur ; règles de comptage SYN / SYN-ACK ; goto 1
  table 1 : règles de transfert (eth_type=IPv4, ipv4_src, ipv4_dst), idle_timeout = 30 s ;
            table-miss -> contrôleur, limitée par un meter (tempête de Packet-In)
"""
import logging
import math
import os
import statistics
import struct
import time
from collections import deque

from ryu.app.wsgi import WSGIApplication
from ryu.base import app_manager
from ryu.controller import ofp_event
from ryu.controller.handler import CONFIG_DISPATCHER, MAIN_DISPATCHER, DEAD_DISPATCHER, set_ev_cls
from ryu.lib import hub
from ryu.lib.packet import arp, ether_types, ethernet, ipv4, packet
from ryu.ofproto import ofproto_v1_3
from ryu.topology import event as topo_event

from riskrouter.config import Params
from riskrouter.cost import relative_gain
from riskrouter.journal import Journal
from riskrouter.metrics import MetricsExporter
from riskrouter.model import FlowEntry, LinkState, flow_id, sw_name
from riskrouter.path_computer import NoPathError, PathComputer
from riskrouter.risk_engine import INDICATORS, RiskEngine

from apps.rest_api import register_rest_api

LOG = logging.getLogger("riskrouter.app")

PROBE_ETHERTYPE = 0x88B5
PROBE_MAGIC = b"RSKP"
PROBE_SRC_MAC = "02:00:00:00:00:fd"
VIRTUAL_MAC = "02:00:00:00:00:fe"
VIRTUAL_IP = "10.11.0.254"
DATA_PREFIX = "10.11.0."
COOKIE_COUNT_SYN = 0xC1
COOKIE_COUNT_SYNACK = 0xC2
COOKIE_FWD = 0xF0          # règles des flux de source inconnue
COOKIE_LEGIT = 0xF1        # règles des flux d'hôtes connus (débit relevé par FLOW_STATS)
METER_ID = 1
PRIO_BASE = (100, 101)
TCP_SYN, TCP_SYNACK = 0x002, 0x012


class Host(object):
    __slots__ = ("ip", "mac", "dpid", "port", "name", "seen")

    def __init__(self, ip, mac, dpid, port, name=None):
        self.ip, self.mac, self.dpid, self.port, self.name = ip, mac, dpid, port, name
        self.seen = time.time()

    def to_dict(self):
        return {"ip": self.ip, "mac": self.mac, "switch": sw_name(self.dpid),
                "port": self.port, "name": self.name}


class PortCounters(object):
    __slots__ = ("t", "rx_p", "tx_p", "rx_b", "tx_b")

    def __init__(self, t, rx_p, tx_p, rx_b, tx_b):
        self.t, self.rx_p, self.tx_p, self.rx_b, self.tx_b = t, rx_p, tx_p, rx_b, tx_b


class RiskRouter(app_manager.RyuApp):
    OFP_VERSIONS = [ofproto_v1_3.OFP_VERSION]
    _CONTEXTS = {"wsgi": WSGIApplication}

    def __init__(self, *args, **kwargs):
        super(RiskRouter, self).__init__(*args, **kwargs)
        self.params = Params.load()
        self.journal = Journal()
        self.risk = RiskEngine(self.params)
        self.paths = PathComputer(self.params, self.risk)
        self.metrics = MetricsExporter(int(os.environ.get("RISK_METRICS_PORT", 8000)))
        self.metrics.set_strategy(self.params.strategy)
        self.api_token = os.environ.get("RISK_API_TOKEN", "changeme-token")
        self.host_names = self.params.as_dict().get("host_names", {})
        self.started_at = time.time()

        # Topology Discovery
        self.datapaths = {}            # dpid -> datapath
        self.ports = {}                # dpid -> {port_no: mac}
        self.link_ports = {}           # dpid -> set(port_no) reliant deux commutateurs
        self.hosts = {}                # ip -> Host
        self.meter_ok = {}             # dpid -> bool

        # Stats Collector
        self.port_counters = {}        # (dpid, port) -> PortCounters
        self.port_rates = {}           # (dpid, port) -> (rx_pps, tx_pps, rx_mbps, tx_mbps)
        self.syn_counters = {}         # dpid -> (syn, synack) cumulés
        self.last_reply = {}           # dpid -> t dernière PortStatsReply
        self.echo_rtt = {}             # dpid -> rtt (s)
        self.echo_hist = {}            # dpid -> deque des derniers RTT
        self.loopback = {}             # dpid -> deque des temps de boucle locale (calibration)
        self.probe_seq = 0
        self.probes = {}               # link_id -> deque[(seq, t_sent, t_recv|None)]
        self.probe_delays = {}         # link_id -> [délais ms du tick]

        # Flow Manager
        self.flows = {}                # flow_id -> FlowEntry
        self.pending_xid = {}          # xid -> (dpid, msg, tentatives, flow_id)
        self.alert_last = {}           # (src, dst) -> dernière alerte no_safe_path

        self.last_tick = None
        self.tick_count = 0
        register_rest_api(kwargs["wsgi"], self)
        self.monitor_thread = hub.spawn(self._monitor_loop)
        self.journal.event("controller_start", "strategy=%s" % self.params.strategy)

    # ======================================================================
    # Envoi OpenFlow (comptage de la surcharge de contrôle)
    # ======================================================================
    def _wrap_send(self, dp):
        if getattr(dp, "_rr_wrapped", False):
            return
        orig = dp.send_msg
        metrics = self.metrics

        def send_msg(msg, *a, **kw):
            res = orig(msg, *a, **kw)
            metrics.of_msg("out", msg.__class__.__name__, len(msg.buf or b""))
            return res
        dp.send_msg = send_msg
        dp._rr_wrapped = True

    def _count_in(self, ev):
        msg = ev.msg
        self.metrics.of_msg("in", msg.__class__.__name__, len(getattr(msg, "buf", b"") or b""))

    # ======================================================================
    # Commutateurs : configuration initiale des tables
    # ======================================================================
    @set_ev_cls(ofp_event.EventOFPSwitchFeatures, CONFIG_DISPATCHER)
    def switch_features(self, ev):
        dp = ev.msg.datapath
        ofp, parser = dp.ofproto, dp.ofproto_parser
        self._wrap_send(dp)
        self.datapaths[dp.id] = dp
        self.journal.switch(dp.id)
        # purge complète puis configuration de base
        dp.send_msg(parser.OFPFlowMod(dp, command=ofp.OFPFC_DELETE, table_id=ofp.OFPTT_ALL,
                                      out_port=ofp.OFPP_ANY, out_group=ofp.OFPG_ANY))
        dp.send_msg(parser.OFPMeterMod(dp, command=ofp.OFPMC_DELETE, meter_id=ofp.OFPM_ALL))
        rate = int(self.params.packet_in_meter_pps)
        dp.send_msg(parser.OFPMeterMod(dp, command=ofp.OFPMC_ADD,
                                       flags=ofp.OFPMF_PKTPS | ofp.OFPMF_BURST, meter_id=METER_ID,
                                       bands=[parser.OFPMeterBandDrop(rate=rate, burst_size=rate // 2)]))
        self.meter_ok[dp.id] = True
        goto1 = [parser.OFPInstructionGotoTable(1)]
        to_ctrl = [parser.OFPActionOutput(ofp.OFPP_CONTROLLER, ofp.OFPCML_NO_BUFFER)]
        # table 0 : sondes de délai/pertes vers le contrôleur (sans meter)
        self._add_flow(dp, 0, 65000, parser.OFPMatch(eth_type=PROBE_ETHERTYPE),
                       [parser.OFPInstructionActions(ofp.OFPIT_APPLY_ACTIONS, to_ctrl)])
        # table 0 : règle de comptage SYN-ACK (indicateur z2) ; SYN par port après PortDesc
        self._add_flow(dp, 0, 200, self._tcp_flags_match(parser, TCP_SYNACK), goto1,
                       cookie=COOKIE_COUNT_SYNACK)
        self._add_flow(dp, 0, 0, parser.OFPMatch(), goto1)
        # table 1 : IPv6 ignoré (bruit ND/MLD), table-miss vers le contrôleur avec meter
        self._add_flow(dp, 1, 5, parser.OFPMatch(eth_type=0x86DD), [])
        self._install_table_miss(dp, with_meter=True)
        dp.send_msg(parser.OFPPortDescStatsRequest(dp, 0))
        for key in [k for k in self.syn_counters if k[0] == dp.id]:
            self.syn_counters.pop(key, None)
        self.journal.event("switch_enter", sw_name(dp.id))

    @staticmethod
    def _tcp_flags_match(parser, flags, in_port=None):
        kw = {"in_port": in_port} if in_port is not None else {}
        return parser.OFPMatch(eth_type=ether_types.ETH_TYPE_IP, ip_proto=6, tcp_flags=flags, **kw)

    def _install_table_miss(self, dp, with_meter):
        ofp, parser = dp.ofproto, dp.ofproto_parser
        to_ctrl = [parser.OFPActionOutput(ofp.OFPP_CONTROLLER, ofp.OFPCML_NO_BUFFER)]
        inst = [parser.OFPInstructionActions(ofp.OFPIT_APPLY_ACTIONS, to_ctrl)]
        if with_meter:
            inst.insert(0, parser.OFPInstructionMeter(METER_ID))
        self._add_flow(dp, 1, 0, parser.OFPMatch(), inst)

    def _add_flow(self, dp, table, priority, match, inst, idle=0, hard=0, cookie=0, flags=0):
        parser = dp.ofproto_parser
        msg = parser.OFPFlowMod(dp, table_id=table, priority=priority, match=match,
                                instructions=inst, idle_timeout=idle, hard_timeout=hard,
                                cookie=cookie, flags=flags)
        dp.send_msg(msg)
        return msg

    @set_ev_cls(ofp_event.EventOFPPortDescStatsReply, MAIN_DISPATCHER)
    def port_desc(self, ev):
        self._count_in(ev)
        dp = ev.msg.datapath
        ofp = dp.ofproto
        ports = {p.port_no: p.hw_addr for p in ev.msg.body if p.port_no <= ofp.OFPP_MAX}
        self.ports[dp.id] = ports
        # règles de comptage des SYN entrants, une par port (indicateur z2 par port)
        parser = dp.ofproto_parser
        goto1 = [parser.OFPInstructionGotoTable(1)]
        for p in ports:
            self._add_flow(dp, 0, 210, self._tcp_flags_match(parser, TCP_SYN, p), goto1,
                           cookie=COOKIE_COUNT_SYN)
        self.journal.ports(dp.id, [(p, mac, None) for p, mac in ports.items()])

    @set_ev_cls(ofp_event.EventOFPStateChange, DEAD_DISPATCHER)
    def state_change(self, ev):
        dp = ev.datapath
        if dp.id is not None and self.datapaths.get(dp.id) is dp:
            self._switch_gone(dp.id)

    def _switch_gone(self, dpid):
        self.datapaths.pop(dpid, None)
        self.ports.pop(dpid, None)
        for lid in self.paths.remove_switch(dpid):
            self.probes.pop(lid, None)
        self.link_ports.pop(dpid, None)
        for key in [k for k in self.port_counters if k[0] == dpid]:
            self.port_counters.pop(key, None)
            self.port_rates.pop(key, None)
            self.risk.forget_port(*key)
        for ip in [ip for ip, h in self.hosts.items() if h.dpid == dpid]:
            self.hosts.pop(ip, None)
        self.last_reply.pop(dpid, None)
        self.journal.event("switch_leave", sw_name(dpid))
        self._handle_failure(lambda f: dpid in f.path.dpids, "switch %s" % sw_name(dpid))

    @set_ev_cls(topo_event.EventSwitchLeave)
    def topo_switch_leave(self, ev):
        dpid = ev.switch.dp.id
        if dpid in self.datapaths and self.datapaths[dpid] is ev.switch.dp:
            self._switch_gone(dpid)

    # ======================================================================
    # Topology Discovery (LLDP via ryu.topology)
    # ======================================================================
    @set_ev_cls(topo_event.EventLinkAdd)
    def link_add(self, ev):
        l = ev.link
        s, d = l.src, l.dst
        if self.paths.graph.has_edge(s.dpid, d.dpid):
            return
        cap = self.params.capacity(sw_name(s.dpid), sw_name(d.dpid))
        st = LinkState(src=(s.dpid, s.port_no), dst=(d.dpid, d.port_no), capacity_mbps=cap,
                       avail_mbps=cap, last_update=time.time())
        self.paths.add_link(st)
        self.link_ports.setdefault(s.dpid, set()).add(s.port_no)
        self.link_ports.setdefault(d.dpid, set()).add(d.port_no)
        self.probes[st.id] = deque(maxlen=int(self.params.probes_per_tick * self.params.probe_window_ticks * 2))
        # un hôte appris par erreur sur un port inter-commutateurs est oublié
        for ip in [ip for ip, h in self.hosts.items()
                   if (h.dpid, h.port) in ((s.dpid, s.port_no), (d.dpid, d.port_no))]:
            self.hosts.pop(ip, None)
        self.journal.link(st)
        self.journal.event("link_add", st.id)

    @set_ev_cls(topo_event.EventLinkDelete)
    def link_delete(self, ev):
        l = ev.link
        self._link_down(l.src.dpid, l.dst.dpid, "EventLinkDelete")

    def _link_down(self, s, d, why):
        st = self.paths.remove_link(s, d)
        if st is None:
            return
        self.metrics.forget_link(st)
        self.probes.pop(st.id, None)
        self.journal.event("link_down", "%s (%s)" % (st.id, why))
        self._handle_failure(lambda f: st.id in f.path.links, st.id)

    @set_ev_cls(ofp_event.EventOFPPortStatus, MAIN_DISPATCHER)
    def port_status(self, ev):
        self._count_in(ev)
        msg = ev.msg
        dp, ofp = msg.datapath, msg.datapath.ofproto
        port = msg.desc
        down = bool(port.state & ofp.OFPPS_LINK_DOWN) or bool(port.config & ofp.OFPPC_PORT_DOWN)
        if msg.reason == ofp.OFPPR_DELETE or down:
            for u, v, data in list(self.paths.graph.edges(data=True)):
                if (u == dp.id and data["src_port"] == port.port_no) or \
                        (v == dp.id and data["dst_port"] == port.port_no):
                    self._link_down(u, v, "OFPPortStatus")

    # ======================================================================
    # Packet-In : ARP (proxy), sondes, flux IPv4
    # ======================================================================
    def is_edge(self, dpid, port):
        return port not in self.link_ports.get(dpid, ()) and port in self.ports.get(dpid, {port: 1})

    def edge_ports(self):
        for dpid, ports in self.ports.items():
            for p in ports:
                if p not in self.link_ports.get(dpid, ()):
                    yield dpid, p

    @set_ev_cls(ofp_event.EventOFPPacketIn, MAIN_DISPATCHER)
    def packet_in(self, ev):
        self._count_in(ev)
        msg = ev.msg
        dp = msg.datapath
        in_port = msg.match["in_port"]
        data = msg.data
        if len(data) < 14:
            return
        eth_type = struct.unpack("!H", data[12:14])[0]
        if eth_type == PROBE_ETHERTYPE:
            self._probe_in(dp.id, in_port, data)
            return
        if eth_type == ether_types.ETH_TYPE_LLDP or eth_type == 0x86DD:
            return
        self.risk.on_packet_in(dp.id, in_port)
        pkt = packet.Packet(data)
        eth = pkt.get_protocol(ethernet.ethernet)
        a = pkt.get_protocol(arp.arp)
        if a is not None:
            self._handle_arp(dp, in_port, eth, a, data)
            return
        ip = pkt.get_protocol(ipv4.ipv4)
        if ip is not None:
            self._handle_ipv4(dp, in_port, ip, data)

    def _learn(self, ip, mac, dpid, port):
        if not ip.startswith(DATA_PREFIX) or ip == VIRTUAL_IP or not self.is_edge(dpid, port):
            return
        h = self.hosts.get(ip)
        if h is None or (h.dpid, h.port, h.mac) != (dpid, port, mac):
            self.hosts[ip] = Host(ip, mac, dpid, port, self.host_names.get(ip))
            self.journal.host(mac, ip, dpid, port, self.host_names.get(ip))
            self.journal.event("host_learn", "%s %s @ %s:%d" % (ip, mac, sw_name(dpid), port))
        else:
            h.seen = time.time()

    def _packet_out(self, dpid, port, data):
        dp = self.datapaths.get(dpid)
        if dp is None:
            return
        ofp, parser = dp.ofproto, dp.ofproto_parser
        dp.send_msg(parser.OFPPacketOut(dp, buffer_id=ofp.OFP_NO_BUFFER, in_port=ofp.OFPP_CONTROLLER,
                                        actions=[parser.OFPActionOutput(port)], data=data))

    def _flood_edges(self, data, exclude=None):
        for dpid, port in list(self.edge_ports()):
            if (dpid, port) != exclude:
                self._packet_out(dpid, port, data)

    def _arp_request(self, target_ip):
        p = packet.Packet()
        p.add_protocol(ethernet.ethernet(dst="ff:ff:ff:ff:ff:ff", src=VIRTUAL_MAC,
                                         ethertype=ether_types.ETH_TYPE_ARP))
        p.add_protocol(arp.arp(opcode=arp.ARP_REQUEST, src_mac=VIRTUAL_MAC, src_ip=VIRTUAL_IP,
                               dst_mac="00:00:00:00:00:00", dst_ip=target_ip))
        p.serialize()
        self._flood_edges(p.data)

    def _handle_arp(self, dp, in_port, eth, a, data):
        self._learn(a.src_ip, a.src_mac, dp.id, in_port)
        if a.opcode == arp.ARP_REQUEST:
            target = self.hosts.get(a.dst_ip)
            if target is not None:
                # proxy ARP : le contrôleur répond à la place de la cible
                p = packet.Packet()
                p.add_protocol(ethernet.ethernet(dst=a.src_mac, src=target.mac,
                                                 ethertype=ether_types.ETH_TYPE_ARP))
                p.add_protocol(arp.arp(opcode=arp.ARP_REPLY, src_mac=target.mac, src_ip=target.ip,
                                       dst_mac=a.src_mac, dst_ip=a.src_ip))
                p.serialize()
                self._packet_out(dp.id, in_port, p.data)
            elif a.dst_ip.startswith(DATA_PREFIX):
                self._flood_edges(data, exclude=(dp.id, in_port))
        elif a.opcode == arp.ARP_REPLY and eth.dst != VIRTUAL_MAC:
            dst = self.hosts.get(a.dst_ip)
            if dst is not None:
                self._packet_out(dst.dpid, dst.port, data)

    def _handle_ipv4(self, dp, in_port, ip, data):
        src_known = ip.src in self.hosts
        if src_known:
            self._learn(ip.src, self.hosts[ip.src].mac, dp.id, in_port)
        dst = self.hosts.get(ip.dst)
        if dst is None:
            if ip.dst.startswith(DATA_PREFIX):
                self._arp_request(ip.dst)
            return
        fid = flow_id(ip.src, ip.dst)
        flow = self.flows.get(fid)
        now = time.time()
        if flow is not None and dp.id in flow.path.dpids:
            # règle expirée sur un commutateur intermédiaire : réinstallation du chemin
            self._install_path(flow.path, flow.ip_src, flow.ip_dst, flow.priority,
                               self._idle(flow.legit), cookie=self._cookie(flow.legit))
            self._forward_from(flow.path, dp.id, data)
            return
        if flow is not None and not self.is_edge(dp.id, in_port):
            # paquet en vol sur l'ancien chemin après un reroutage : acheminé sans modifier l'état
            try:
                tmp = self.paths.best_path(dp.id, dst.dpid, dst.port)
                self._packet_out(dp.id, tmp.hops[0][1], data)
            except NoPathError:
                pass
            return
        try:
            path = self.paths.best_path(dp.id, dst.dpid, dst.port)
        except NoPathError as exc:
            self._install_drop(dp, ip.src, ip.dst, str(exc))
            return
        if self.paths.last_no_safe_path:
            self._alert_no_safe_path(dp.id, dst.dpid, fid, path, now)
        prio = PRIO_BASE[0]
        flow = FlowEntry(flow_id=fid, ip_src=ip.src, ip_dst=ip.dst, proto=ip.proto,
                         src_dpid=dp.id, dst_dpid=dst.dpid, dst_port=dst.port, path=path,
                         priority=prio, installed_at=now, last_change=now, legit=src_known)
        self._count_new_flow(path, in_port, ip.src)
        self._install_path(path, ip.src, ip.dst, prio, self._idle(src_known),
                           cookie=self._cookie(src_known))
        self.flows[fid] = flow
        self._forward_from(path, dp.id, data)
        if src_known:
            pid = self.journal.path(path, now)
            self.journal.flow(flow, pid)
            flow._path_id = pid

    def _alert_no_safe_path(self, src, dst, fid, path, now):
        """Alerte no_safe_path journalisée au plus une fois toutes les 10 s par couple (src, dst)."""
        self.metrics.no_safe_path.inc()
        key = (src, dst)
        if now - self.alert_last.get(key, 0.0) >= 10.0:
            self.alert_last[key] = now
            self.journal.event("no_safe_path", "%s->%s : repli sur le chemin de risque minimal %s "
                               "(ex. flux %s)" % (sw_name(src), sw_name(dst), path.label(), fid))

    def _count_new_flow(self, path, in_port, ip_src):
        """Imputation des indicateurs z4/z5 aux ports d'entrée et de sortie de chaque saut."""
        prev_in = in_port
        for i, (dpid, out_port) in enumerate(path.hops):
            self.risk.on_new_flow(dpid, prev_in, ip_src)
            self.risk.on_new_flow(dpid, out_port, ip_src)
            if i < len(path.links):
                prev_in = self.paths.links[path.links[i]].dst[1]

    @staticmethod
    def _cookie(legit):
        return COOKIE_LEGIT if legit else COOKIE_FWD

    def _idle(self, legit):
        return int(self.params.idle_timeout_s) if legit else 10

    def _forward_from(self, path, dpid, data):
        for d, port in path.hops:
            if d == dpid:
                self._packet_out(d, port, data)
                return

    def _install_drop(self, dp, src, dst, why):
        parser = dp.ofproto_parser
        match = parser.OFPMatch(eth_type=ether_types.ETH_TYPE_IP, ipv4_src=src, ipv4_dst=dst)
        self._add_flow(dp, 1, 300, match, [], hard=5, cookie=COOKIE_FWD)
        self.journal.event("no_path", "%s->%s : %s (règle drop 5 s)" % (src, dst, why))

    # ======================================================================
    # Flow Manager : installation et make-before-break
    # ======================================================================
    def _install_path(self, path, src, dst, priority, idle, flow_id_=None, cookie=COOKIE_FWD):
        """Installe les règles de l'aval vers l'amont puis la règle d'entrée."""
        for i, (dpid, out_port) in enumerate(reversed(path.hops)):
            dp = self.datapaths.get(dpid)
            if dp is None:
                continue
            ofp, parser = dp.ofproto, dp.ofproto_parser
            match = parser.OFPMatch(eth_type=ether_types.ETH_TYPE_IP, ipv4_src=src, ipv4_dst=dst)
            inst = [parser.OFPInstructionActions(ofp.OFPIT_APPLY_ACTIONS,
                                                 [parser.OFPActionOutput(out_port)])]
            ingress = i == len(path.hops) - 1
            msg = self._add_flow(dp, 1, priority, match, inst, idle=idle, cookie=cookie,
                                 flags=ofp.OFPFF_SEND_FLOW_REM if ingress else 0)
            self.pending_xid[msg.xid] = (dpid, msg, 0, flow_id_)
        if len(self.pending_xid) > 5000:
            for k in list(self.pending_xid)[:-2000]:
                self.pending_xid.pop(k, None)

    def _delete_path_rules(self, path, src, dst, priority, keep=()):
        for dpid in path.dpids:
            dp = self.datapaths.get(dpid)
            if dp is None:
                continue
            ofp, parser = dp.ofproto, dp.ofproto_parser
            match = parser.OFPMatch(eth_type=ether_types.ETH_TYPE_IP, ipv4_src=src, ipv4_dst=dst)
            dp.send_msg(parser.OFPFlowMod(dp, table_id=1, command=ofp.OFPFC_DELETE_STRICT,
                                          priority=priority, match=match, out_port=ofp.OFPP_ANY,
                                          out_group=ofp.OFPG_ANY))

    def reroute(self, flow, new_path, motif, now):
        """Make-before-break : nouveau chemin (priorité alternée), barrière, puis suppression."""
        old_path, old_prio = flow.path, flow.priority
        new_prio = PRIO_BASE[1] if old_prio == PRIO_BASE[0] else PRIO_BASE[0]
        self._install_path(new_path, flow.ip_src, flow.ip_dst, new_prio,
                           self._idle(flow.legit), flow.flow_id, self._cookie(flow.legit))
        self.paths.move_load(old_path, new_path, flow.rate_mbps)
        flow._bytes = None  # nouveau compteur sur la nouvelle règle d'entrée
        for dpid in set(new_path.dpids):
            dp = self.datapaths.get(dpid)
            if dp is not None:
                dp.send_msg(dp.ofproto_parser.OFPBarrierRequest(dp))
        hub.spawn_after(0.15, self._delete_path_rules, old_path, flow.ip_src, flow.ip_dst, old_prio)
        gain = relative_gain(new_path.cost, self.paths.path_cost(old_path))
        flow.path, flow.priority = new_path, new_prio
        flow.last_change = now
        flow.changes += 1
        self.metrics.inc_path_change(self.params.strategy, motif)
        if flow.legit:
            old_id = getattr(flow, "_path_id", None)
            new_id = self.journal.path(new_path, now)
            flow._path_id = new_id
            self.journal.decision(flow, now, old_id, new_id, gain, motif, self.params.strategy,
                                  old_path.label(), new_path.label())
            LOG.info("reroute %s : %s -> %s (%s, gain %.0f%%)", flow.flow_id, old_path.label(),
                     new_path.label(), motif, 100 * gain)

    def _handle_failure(self, affected, what):
        """Reroutage immédiat (sans T_dwell) des flux traversant l'élément en panne."""
        now = time.time()
        self.paths.refresh_risk()
        for flow in list(self.flows.values()):
            if not affected(flow):
                continue
            if flow.src_dpid not in self.datapaths:
                self.flows.pop(flow.flow_id, None)
                continue
            try:
                cand = self.paths.best_path(flow.src_dpid, flow.dst_dpid, flow.dst_port)
            except NoPathError:
                dp = self.datapaths.get(flow.src_dpid)
                if dp is not None:
                    self._install_drop(dp, flow.ip_src, flow.ip_dst, "panne %s" % what)
                self.flows.pop(flow.flow_id, None)
                continue
            self.reroute(flow, cand, "panne", now)

    @set_ev_cls(ofp_event.EventOFPFlowRemoved, MAIN_DISPATCHER)
    def flow_removed(self, ev):
        self._count_in(ev)
        msg = ev.msg
        if msg.cookie not in (COOKIE_FWD, COOKIE_LEGIT) or msg.table_id != 1:
            return
        src, dst = msg.match.get("ipv4_src"), msg.match.get("ipv4_dst")
        flow = self.flows.get(flow_id(src, dst))
        if flow is not None and flow.priority == msg.priority and \
                flow.src_dpid == msg.datapath.id and \
                msg.reason == msg.datapath.ofproto.OFPRR_IDLE_TIMEOUT:
            self.flows.pop(flow.flow_id, None)
            self._delete_path_rules(flow.path, src, dst, flow.priority)

    @set_ev_cls(ofp_event.EventOFPErrorMsg, MAIN_DISPATCHER)
    def error_msg(self, ev):
        self._count_in(ev)
        msg = ev.msg
        dp = msg.datapath
        ofp = dp.ofproto
        if msg.type == ofp.OFPET_METER_MOD_FAILED or \
                (msg.type == ofp.OFPET_BAD_INSTRUCTION and self.meter_ok.get(dp.id)):
            if self.meter_ok.get(dp.id):
                self.meter_ok[dp.id] = False
                self._install_table_miss(dp, with_meter=False)
                self.journal.event("meter_unsupported", sw_name(dp.id))
            return
        pend = self.pending_xid.pop(msg.xid, None)
        if pend is not None:
            dpid, fm, tries, fid = pend
            if tries < 3 and dpid in self.datapaths:
                fm.xid = None
                self.datapaths[dpid].send_msg(fm)
                self.pending_xid[fm.xid] = (dpid, fm, tries + 1, fid)
                self.journal.event("flow_mod_retry", "%s essai %d" % (sw_name(dpid), tries + 1))
            else:
                self.journal.event("flow_mod_failed", "%s flux %s" % (sw_name(dpid), fid))
        else:
            self.journal.event("of_error", "%s type=%d code=%d" % (sw_name(dp.id), msg.type, msg.code))

    @set_ev_cls(ofp_event.EventOFPBarrierReply, MAIN_DISPATCHER)
    def barrier_reply(self, ev):
        self._count_in(ev)

    # ======================================================================
    # Stats Collector
    # ======================================================================
    def _monitor_loop(self):
        hub.sleep(3)
        while True:
            t0 = time.time()
            try:
                self.control_step()
            except Exception:
                LOG.exception("erreur dans la boucle de contrôle")
            try:
                self.request_stats()
            except Exception:
                LOG.exception("erreur de collecte")
            self.metrics.loop_seconds.set(time.time() - t0)
            hub.sleep(max(0.05, self.params.period_s - (time.time() - t0)))

    def request_stats(self):
        for dp in list(self.datapaths.values()):
            ofp, parser = dp.ofproto, dp.ofproto_parser
            # écho envoyé en premier : son RTT ne doit pas inclure le traitement des stats
            dp.send_msg(parser.OFPEchoRequest(dp, data=b"RR" + struct.pack("!d", time.time())))
            dp.send_msg(parser.OFPPortStatsRequest(dp, 0, ofp.OFPP_ANY))
            dp.send_msg(parser.OFPFlowStatsRequest(dp, 0, table_id=0, out_port=ofp.OFPP_ANY,
                                                   out_group=ofp.OFPG_ANY, cookie=0xC0,
                                                   cookie_mask=0xF0))
            dp.send_msg(parser.OFPFlowStatsRequest(dp, 0, table_id=1, out_port=ofp.OFPP_ANY,
                                                   out_group=ofp.OFPG_ANY, cookie=COOKIE_LEGIT,
                                                   cookie_mask=0xFF))
        self.send_probes()

    LOOPBACK_PORT = 0xFFFFFFFD  # marqueur de sonde de calibration (OFPP_CONTROLLER)

    def _probe_frame(self, dpid, port, t):
        self.probe_seq += 1
        payload = PROBE_MAGIC + struct.pack("!QIId", dpid, port, self.probe_seq, t)
        return self.probe_seq, (b"\xff\xff\xff\xff\xff\xff" +
                                bytes.fromhex(PROBE_SRC_MAC.replace(":", "")) +
                                struct.pack("!H", PROBE_ETHERTYPE) + payload + b"\x00" * 8)

    def send_probes(self):
        """Sondes horodatées par lien + sondes de calibration en boucle locale par commutateur.

        délai(l) = T(contrôleur -> A -> lien -> B -> contrôleur) - (c_A + c_B) / 2,
        où c_X est le temps aller-retour packet-out -> packet-in mesuré sur X sans lien.
        """
        for dpid, dp in list(self.datapaths.items()):
            for _ in range(3):
                _, frame = self._probe_frame(dpid, self.LOOPBACK_PORT, time.time())
                self._packet_out(dpid, dp.ofproto.OFPP_CONTROLLER, frame)
        n = int(self.params.probes_per_tick)
        for lid, st in list(self.paths.links.items()):
            dpid, port = st.src
            dp = self.datapaths.get(dpid)
            if dp is None or lid not in self.probes:
                continue
            for _ in range(n):
                t = time.time()
                seq, frame = self._probe_frame(dpid, port, t)
                self.probes[lid].append([seq, t, None])
                self._packet_out(dpid, port, frame)

    def _probe_in(self, dpid, in_port, data):
        body = data[14:]
        if not body.startswith(PROBE_MAGIC) or len(body) < 4 + 24:
            return
        sdpid, sport, seq, t_sent = struct.unpack("!QIId", body[4:28])
        now = time.time()
        if sport == self.LOOPBACK_PORT:
            if sdpid == dpid:
                self.loopback.setdefault(dpid, deque(maxlen=30)).append(now - t_sent)
            return
        if not self.paths.graph.has_edge(sdpid, dpid):
            return
        lid = self.paths.graph[sdpid][dpid]["link"]
        q = self.probes.get(lid)
        if q is None:
            return
        for rec in reversed(q):
            if rec[0] == seq:
                rec[2] = now
                break
        corr = (self._calib(sdpid) + self._calib(dpid)) / 2.0
        self.probe_delays.setdefault(lid, []).append(max(0.0, (now - t_sent - corr) * 1000.0))

    def _calib(self, dpid):
        hist = self.loopback.get(dpid)
        if hist:
            return statistics.median(hist)
        return self.echo_rtt.get(dpid, 0.0)

    @set_ev_cls(ofp_event.EventOFPEchoReply, MAIN_DISPATCHER)
    def echo_reply(self, ev):
        self._count_in(ev)
        data = ev.msg.data or b""
        if data[:2] == b"RR" and len(data) >= 10:
            rtt = time.time() - struct.unpack("!d", data[2:10])[0]
            # minimum glissant : estimation robuste du temps de transit du canal de contrôle
            hist = self.echo_hist.setdefault(ev.msg.datapath.id, deque(maxlen=10))
            hist.append(rtt)
            self.echo_rtt[ev.msg.datapath.id] = min(hist)

    @set_ev_cls(ofp_event.EventOFPPortStatsReply, MAIN_DISPATCHER)
    def on_port_stats(self, ev):
        self._count_in(ev)
        dp = ev.msg.datapath
        now = time.time()
        self.last_reply[dp.id] = now
        for s in ev.msg.body:
            if s.port_no > dp.ofproto.OFPP_MAX:
                continue
            key = (dp.id, s.port_no)
            cur = PortCounters(now, s.rx_packets, s.tx_packets, s.rx_bytes, s.tx_bytes)
            prev = self.port_counters.get(key)
            self.port_counters[key] = cur
            if prev is None:
                continue
            dt = cur.t - prev.t
            d = (cur.rx_p - prev.rx_p, cur.tx_p - prev.tx_p, cur.rx_b - prev.rx_b, cur.tx_b - prev.tx_b)
            if dt <= 0 or min(d) < 0:
                # compteurs incohérents (remise à zéro) : nouvelle ligne de base
                self.journal.event("counter_reset", "%s:%d" % (sw_name(dp.id), s.port_no))
                continue
            rx_pps, tx_pps = d[0] / dt, d[1] / dt
            self.port_rates[key] = (rx_pps, tx_pps, d[2] * 8 / dt / 1e6, d[3] * 8 / dt / 1e6)
            self.risk.set_port_pps(dp.id, s.port_no, max(rx_pps, tx_pps))

    @set_ev_cls(ofp_event.EventOFPFlowStatsReply, MAIN_DISPATCHER)
    def on_flow_stats(self, ev):
        self._count_in(ev)
        dp = ev.msg.datapath
        now = time.time()
        for s in ev.msg.body:
            if s.cookie == COOKIE_LEGIT:
                self._flow_rate(dp.id, s, now)
                continue
            if s.cookie == COOKIE_COUNT_SYN:
                key = (dp.id, s.match.get("in_port"))
            elif s.cookie == COOKIE_COUNT_SYNACK:
                key = (dp.id, None)
            else:
                continue
            prev = self.syn_counters.get(key)
            self.syn_counters[key] = s.packet_count
            if prev is None:
                continue
            delta = s.packet_count - prev
            if delta < 0:
                continue  # compteur remis à zéro
            if key[1] is None:
                self.risk.set_synack(dp.id, delta)
            else:
                self.risk.set_syn_in(dp.id, key[1], delta)

    def _flow_rate(self, dpid, s, now):
        """Débit d'un flux légitime mesuré sur sa règle d'entrée (octets / s)."""
        flow = self.flows.get(flow_id(s.match.get("ipv4_src"), s.match.get("ipv4_dst")))
        if flow is None or flow.src_dpid != dpid or s.priority != flow.priority:
            return
        prev = getattr(flow, "_bytes", None)
        flow._bytes = (s.byte_count, now)
        if prev is None or s.byte_count < prev[0] or now - prev[1] <= 0:
            return
        rate = (s.byte_count - prev[0]) * 8 / (now - prev[1]) / 1e6
        flow.rate_mbps = rate if not flow.rate_mbps else 0.5 * flow.rate_mbps + 0.5 * rate

    # ======================================================================
    # Boucle périodique (algorithme 1)
    # ======================================================================
    def _update_link_measures(self, now):
        period = self.params.period_s
        window = period * self.params.probe_window_ticks
        for lid, st in self.paths.links.items():
            rates = self.port_rates.get(st.src)
            if rates is not None:
                st.tx_mbps = rates[3]
                st.avail_mbps = max(0.0, st.capacity_mbps - rates[3])
                st.pps = max(rates[0], rates[1])
            delays = self.probe_delays.pop(lid, [])
            if delays:
                d = statistics.median(delays)
                if st.nominal_delay_ms is None or d < st.nominal_delay_ms:
                    st.nominal_delay_ms = d if st.nominal_delay_ms is None else \
                        0.9 * st.nominal_delay_ms + 0.1 * d
                nom = max(st.nominal_delay_ms or d, 0.5)
                if d > 10 * nom:
                    d = 10 * nom  # mesure aberrante bornée
                # lissage EWMA : amortit le bruit de file d'attente des sondes
                st.delay_ms = d if st.delay_ms <= 0 else 0.5 * st.delay_ms + 0.5 * d
            q = self.probes.get(lid)
            if q:
                judged = [r for r in q if now - window <= r[1] <= now - 1.0]
                if judged:
                    lost = sum(1 for r in judged if r[2] is None)
                    st.loss = lost / float(len(judged))
            last = self.last_reply.get(st.src[0], 0)
            st.stale = now - last > 3 * period
            st.last_update = now

    def control_step(self):
        now = time.time()
        dt = self.params.period_s if self.last_tick is None else now - self.last_tick
        self.last_tick = now
        self.tick_count += 1
        self._update_link_measures(now)
        ports = [k for k in self.port_counters]
        self.risk.update(dt, ports)
        self.paths.refresh_risk()
        node_risks = self.risk.all_node_risks()
        strategy = self.params.strategy

        score_rows = []
        ends = self.access_switches()
        for lid, st in self.paths.links.items():
            perf = self.paths.perf(lid)
            r_eff = self.paths.r_eff(lid, ends)
            cost = self.paths.link_cost(lid, endpoints=ends)
            self.metrics.publish_link(st, cost, perf, r_eff, r_eff >= self.params.r_max)
            worst = max((st.src, st.dst), key=lambda k: self.risk.port_r(*k))
            raw = max(self.risk.port_raw.get(st.src, (0,))[0], self.risk.port_raw.get(st.dst, (0,))[0])
            score_rows.append((lid, raw, r_eff, self.risk.explain(*worst)["contributions"]))
        node_ind = {}
        for (dpid, port), z in self.risk.port_z.items():
            cur = node_ind.setdefault(dpid, {k: 0.0 for k in INDICATORS})
            for k, v in zip(INDICATORS, z):
                cur[k] = max(cur[k], float(v))
        self.metrics.publish_nodes(node_risks, node_ind)
        self.metrics.flows_active.labels(kind="legit").set(sum(1 for f in self.flows.values() if f.legit))
        self.metrics.flows_active.labels(kind="other").set(sum(1 for f in self.flows.values() if not f.legit))
        if self.tick_count % 1 == 0:
            self.journal.measures(now, list(self.paths.links.values()))
            self.journal.scores(now, score_rows)

        if strategy == "hop":
            return
        cache = {}
        for flow in list(self.flows.values()):
            if flow.src_dpid not in self.datapaths:
                continue
            if any(self.paths.links.get(l) is not None and self.paths.links[l].stale
                   for l in flow.path.links):
                continue  # statistiques périmées : aucun reroutage fondé sur elles
            key = (flow.src_dpid, flow.dst_dpid, flow.dst_port)
            extra = self.paths.projected_load(flow)
            if extra is not None:
                # évaluation prédictive propre au flux (charge projetée sur le chemin candidat)
                try:
                    cand = self.paths.best_path(*key, extra=extra)
                    unsafe = self.paths.last_no_safe_path
                except NoPathError:
                    cand, unsafe = None, False
            else:
                if key not in cache:
                    try:
                        cache[key] = (self.paths.best_path(*key), self.paths.last_no_safe_path)
                    except NoPathError:
                        cache[key] = (None, False)
                cand, unsafe = cache[key]
            if cand is None or any(self.paths.links[l].stale for l in cand.links):
                continue
            if self.paths.should_reroute(flow, cand, now):
                motif = self._motif(flow.path)
                if unsafe:
                    self._alert_no_safe_path(key[0], key[1], flow.flow_id, cand, now)
                self.reroute(flow, cand, motif, now)

    def _motif(self, path):
        if self.params.strategy == "risk":
            ends = (path.dpids[0], path.dpids[-1])
            r = max([self.paths.r_eff(l, ends) for l in path.links if l in self.paths.links] or [0.0])
            if r >= 0.2:
                return "risque"
        return "performance"

    # ======================================================================
    # Services utilisés par l'API REST
    # ======================================================================
    def set_strategy(self, s):
        self.params.set_strategy(s)
        self.metrics.set_strategy(s)
        self.journal.event("strategy", s)
        if s == "hop":
            # retour immédiat au plus court chemin en nombre de sauts
            now = time.time()
            for flow in list(self.flows.values()):
                try:
                    cand = self.paths.best_path(flow.src_dpid, flow.dst_dpid, flow.dst_port, "hop")
                except NoPathError:
                    continue
                if not cand.same_route(flow.path):
                    self.reroute(flow, cand, "performance", now)

    def reset_state(self):
        """Remise à zéro entre deux campagnes (risque, flux, décisions)."""
        for flow in list(self.flows.values()):
            self._delete_path_rules(flow.path, flow.ip_src, flow.ip_dst, flow.priority)
        self.flows.clear()
        self.risk.reset()
        self.port_counters.clear()
        self.port_rates.clear()
        self.syn_counters.clear()
        self.journal.purge_series()
        self.journal.event("reset", "état remis à zéro")

    def access_switches(self):
        """Commutateurs d'accès (au moins un hôte rattaché) : extrémités possibles d'un flux."""
        return tuple({h.dpid for h in self.hosts.values()})

    def link_view(self, st):
        """Vue d'un lien pour l'API et l'interface.

        `risk` est le risque effectif vu par un flux entre hôtes : le risque nœud des
        commutateurs d'accès (extrémités possibles, éq. 5.6) n'est pas imputé, celui des
        commutateurs de transit l'est. `risk_link` est le risque propre du lien."""
        lid = st.id
        ends = self.access_switches()
        r_eff = self.paths.r_eff(lid, ends)
        cost = self.paths.link_cost(lid, endpoints=ends)
        d = st.to_dict()
        d.update({
            "risk": round(r_eff, 4),
            "risk_link": round(self.risk.link_risk(st.src[0], st.src[1], st.dst[0], st.dst[1]), 4),
            "perf_cost": round(self.paths.perf(lid), 4),
            "cost": None if math.isinf(cost) else round(cost, 4),
            "excluded": r_eff >= self.params.r_max,
            "nominal_delay_ms": None if st.nominal_delay_ms is None else round(st.nominal_delay_ms, 3),
        })
        return d
