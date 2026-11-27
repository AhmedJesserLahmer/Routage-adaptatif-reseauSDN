import math

from prometheus_client import generate_latest

from riskrouter.metrics import MetricsExporter
from riskrouter.model import LinkState


def test_exporter_format():
    m = MetricsExporter(start=False)
    st = LinkState(src=(2, 2), dst=(3, 1), delay_ms=5.0, loss=0.01)
    m.publish_link(st, math.inf, 0.3, 0.91, True)
    m.publish_nodes({2: 0.9}, {2: {"z1": 1.0}})
    m.inc_path_change("risk", "risque")
    m.of_msg("out", "OFPFlowMod", 80)
    m.set_strategy("risk")
    text = generate_latest(m.registry).decode()
    assert 'link_risk{dst="s3",src="s2"} 0.91' in text
    assert 'link_cost{dst="s3",src="s2"} +Inf' in text
    assert 'path_changes_total{motif="risque",strategy="risk"} 1.0' in text
    assert 'node_risk{switch="s2"} 0.9' in text
    assert 'routing_strategy{strategy="risk"} 1.0' in text
    m.forget_link(st)
    m.forget_link(st)
    assert 'link_risk{dst="s3"' not in generate_latest(m.registry).decode()
