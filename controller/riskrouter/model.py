"""Classes de données (diagramme de classes §6.6)."""
from dataclasses import dataclass, field
from typing import List, Optional, Tuple

DPID = int
PortNo = int


def sw_name(dpid):
    return "s%d" % dpid


def link_id(src_dpid, src_port, dst_dpid, dst_port):
    """Identifiant textuel d'un lien orienté, ex. 's2:3-s3:1'."""
    return "s%d:%d-s%d:%d" % (src_dpid, src_port, dst_dpid, dst_port)


def parse_link_id(lid):
    """'s2:3-s3:1' -> (2, 3, 3, 1). Lève ValueError si le format est invalide."""
    try:
        a, b = lid.split("-")
        sa, pa = a.split(":")
        sb, pb = b.split(":")
        if not (sa.startswith("s") and sb.startswith("s")):
            raise ValueError
        return int(sa[1:]), int(pa), int(sb[1:]), int(pb)
    except (ValueError, AttributeError):
        raise ValueError("invalid link id: %r" % (lid,))


@dataclass
class LinkState:
    """État mesuré d'un lien orienté (interface I3)."""
    src: Tuple[DPID, PortNo]
    dst: Tuple[DPID, PortNo]
    capacity_mbps: float = 100.0
    delay_ms: float = 0.0
    nominal_delay_ms: Optional[float] = None
    avail_mbps: float = 100.0
    loss: float = 0.0
    tx_mbps: float = 0.0
    pps: float = 0.0
    up: bool = True
    stale: bool = False
    last_update: float = 0.0

    @property
    def id(self):
        return link_id(self.src[0], self.src[1], self.dst[0], self.dst[1])

    def to_dict(self):
        return {
            "id": self.id,
            "src": sw_name(self.src[0]), "src_port": self.src[1],
            "dst": sw_name(self.dst[0]), "dst_port": self.dst[1],
            "capacity_mbps": self.capacity_mbps,
            "delay_ms": round(self.delay_ms, 3),
            "avail_mbps": round(self.avail_mbps, 3),
            "tx_mbps": round(self.tx_mbps, 3),
            "pps": round(self.pps, 1),
            "loss": round(self.loss, 4),
            "up": self.up, "stale": self.stale,
        }


@dataclass
class Path:
    """Chemin : suite de (dpid, port de sortie) ; le dernier saut sort vers l'hôte."""
    hops: List[Tuple[DPID, PortNo]]
    links: List[str] = field(default_factory=list)
    cost: float = 0.0

    @property
    def dpids(self):
        return [d for d, _ in self.hops]

    def label(self):
        return "-".join(sw_name(d) for d in self.dpids)

    def same_route(self, other):
        return other is not None and self.hops == other.hops

    def to_dict(self):
        return {"switches": [sw_name(d) for d in self.dpids], "label": self.label(),
                "links": list(self.links), "cost": _finite(self.cost)}


@dataclass
class FlowEntry:
    """Flux actif suivi par le Flow Manager."""
    flow_id: str
    ip_src: str
    ip_dst: str
    proto: int
    src_dpid: DPID
    dst_dpid: DPID
    dst_port: PortNo
    path: Path
    priority: int
    installed_at: float
    last_change: float
    legit: bool = True
    changes: int = 0
    rate_mbps: float = 0.0

    def to_dict(self):
        return {"id": self.flow_id, "ip_src": self.ip_src, "ip_dst": self.ip_dst,
                "proto": self.proto, "path": self.path.to_dict(),
                "installed_at": self.installed_at, "last_change": self.last_change,
                "changes": self.changes, "legit": self.legit,
                "rate_mbps": round(self.rate_mbps, 2)}


def flow_id(ip_src, ip_dst):
    return "%s->%s" % (ip_src, ip_dst)


def _finite(x):
    import math
    return x if math.isfinite(x) else None
