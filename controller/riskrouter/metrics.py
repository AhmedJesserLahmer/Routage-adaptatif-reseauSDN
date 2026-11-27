"""Prometheus Exporter (§6.8, chapitre 7) – expose /metrics sur le port 8000."""
import logging
import math

from prometheus_client import CollectorRegistry, Counter, Gauge, make_wsgi_app

from .model import sw_name

LOG = logging.getLogger("riskrouter.metrics")


class MetricsExporter:
    def __init__(self, port=8000, registry=None, start=True):
        self.port = port
        self.registry = registry or CollectorRegistry()
        r = self.registry
        lbl = ["src", "dst"]
        self.link_cost = Gauge("link_cost", "Coût total C(l) du lien (stratégie courante)", lbl, registry=r)
        self.link_perf_cost = Gauge("link_perf_cost", "Coût de performance C_perf(l)", lbl, registry=r)
        self.link_risk = Gauge("link_risk", "Risque effectif R_eff du lien", lbl, registry=r)
        self.link_delay = Gauge("link_delay_ms", "Délai mesuré du lien (ms)", lbl, registry=r)
        self.link_loss = Gauge("link_loss_ratio", "Taux de pertes mesuré", lbl, registry=r)
        self.link_avail = Gauge("link_avail_mbps", "Bande passante disponible (Mbit/s)", lbl, registry=r)
        self.link_tx = Gauge("link_tx_mbps", "Débit émis sur le lien (Mbit/s)", lbl, registry=r)
        self.link_excluded = Gauge("link_excluded", "1 si le lien est exclu (R_eff >= R_max)", lbl, registry=r)
        self.node_risk = Gauge("node_risk", "Risque du commutateur", ["switch"], registry=r)
        self.indicator = Gauge("risk_indicator", "Indicateur normalisé z~i (max des ports)",
                               ["switch", "indicator"], registry=r)
        self.path_changes = Counter("path_changes", "Changements de chemin", ["strategy", "motif"],
                                    registry=r)
        self.of_messages = Counter("of_messages", "Messages OpenFlow", ["direction", "type"], registry=r)
        self.of_bytes = Counter("of_bytes", "Octets OpenFlow", ["direction"], registry=r)
        self.flows_active = Gauge("flows_active", "Flux actifs suivis", ["kind"], registry=r)
        self.strategy = Gauge("routing_strategy", "Stratégie active (1 = active)", ["strategy"], registry=r)
        self.no_safe_path = Counter("no_safe_path", "Alertes no_safe_path", registry=r)
        self.api_auth_failures = Counter("api_auth_failures", "Requêtes API refusées (401)", registry=r)
        self.loop_seconds = Gauge("controller_loop_seconds", "Durée de la boucle périodique", registry=r)
        if start:
            self.start_server()

    def start_server(self):  # pragma: no cover - nécessite eventlet (Ryu)
        """Serveur HTTP vert (eventlet), compatible avec la boucle de Ryu."""
        try:
            import eventlet
            import eventlet.wsgi
            sock = eventlet.listen(("0.0.0.0", self.port))
            app = make_wsgi_app(self.registry)
            eventlet.spawn(eventlet.wsgi.server, sock, app, log_output=False)
            LOG.info("exporter Prometheus sur :%d/metrics", self.port)
        except OSError as exc:
            LOG.error("exporter indisponible : %s", exc)

    def publish_link(self, st, cost, perf, r_eff, excluded):
        lab = dict(src=sw_name(st.src[0]), dst=sw_name(st.dst[0]))
        self.link_cost.labels(**lab).set(cost if not math.isnan(cost) else 0)
        self.link_perf_cost.labels(**lab).set(perf)
        self.link_risk.labels(**lab).set(r_eff)
        self.link_delay.labels(**lab).set(st.delay_ms)
        self.link_loss.labels(**lab).set(st.loss)
        self.link_avail.labels(**lab).set(st.avail_mbps)
        self.link_tx.labels(**lab).set(st.tx_mbps)
        self.link_excluded.labels(**lab).set(1 if excluded else 0)

    def forget_link(self, st):
        lab = (sw_name(st.src[0]), sw_name(st.dst[0]))
        for g in (self.link_cost, self.link_perf_cost, self.link_risk, self.link_delay,
                  self.link_loss, self.link_avail, self.link_tx, self.link_excluded):
            try:
                g.remove(*lab)
            except KeyError:
                pass

    def publish_nodes(self, node_risks, node_indicators):
        for dpid, r in node_risks.items():
            self.node_risk.labels(switch=sw_name(dpid)).set(r)
        for dpid, z in node_indicators.items():
            for name, v in z.items():
                self.indicator.labels(switch=sw_name(dpid), indicator=name).set(v)

    def inc_path_change(self, strategy, motif):
        self.path_changes.labels(strategy=strategy, motif=motif).inc()

    def of_msg(self, direction, msg_type, nbytes=0):
        self.of_messages.labels(direction=direction, type=msg_type).inc()
        if nbytes:
            self.of_bytes.labels(direction=direction).inc(nbytes)

    def set_strategy(self, active):
        for s in ("hop", "perf", "risk"):
            self.strategy.labels(strategy=s).set(1 if s == active else 0)
