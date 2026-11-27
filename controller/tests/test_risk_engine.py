import math

import numpy as np
import pytest

from riskrouter import risk_engine as re_
from riskrouter.risk_engine import IsolationForestScorer, RiskEngine

from conftest import FixedIF, NoIF


def test_normalisations_bounds():
    assert re_.norm_z1(500, 0) == 0.0                       # sous le plancher
    assert re_.norm_z1(20000, 1000) == pytest.approx(1.0)   # 20x la ligne de base
    assert 0 < re_.norm_z1(5000, 1000) < 1
    assert re_.norm_z2(5, 0) == 0.0                         # trop peu de SYN
    assert re_.norm_z2(100, 0) == 1.0
    assert re_.norm_z2(100, 99) == pytest.approx(0.0)
    assert re_.norm_z3(25) == pytest.approx(0.5)
    assert re_.norm_z4(500) == 1.0
    assert re_.norm_z5(["10.0.0.1"] * 3) == 0.0


def test_source_entropy():
    assert re_.source_entropy([]) == 0.0
    assert re_.source_entropy(["a"] * 10) == 0.0
    assert re_.source_entropy(["a", "b"] * 5) == pytest.approx(1.0)
    many = ["10.%d.0.1" % i for i in range(64)]
    assert re_.norm_z5(many) == pytest.approx(1.0)


def test_nominal_traffic_has_low_risk(engine):
    engine.set_port_pps(1, 1, 2000)
    for _ in range(5):
        engine.set_port_pps(1, 1, 2500)
        engine.update(2.0, [(1, 1)])
    assert engine.port_r(1, 1) < 0.1


def test_flooding_port_exceeds_rmax(engine, params):
    key = (2, 4)
    engine.set_port_pps(*key, 1500)
    engine.update(2.0, [key])
    engine.set_port_pps(*key, 60000)
    for i in range(400):
        engine.on_new_flow(2, 4, "198.51.%d.%d" % (i % 250, i // 250))
    engine.set_syn_in(2, 4, 900)
    engine.set_synack(2, 0)
    for _ in range(100):
        engine.on_packet_in(2, 4)
    engine.update(2.0, [key])
    assert engine.port_r(*key) >= params.r_max
    assert engine.node_risk(2) == engine.port_r(*key)


def test_decay_after_attack(engine):
    key = (2, 4)
    engine.port_risk[key] = 1.0
    for _ in range(30):                     # 60 s sans alerte
        engine.update(2.0, [key])
    assert engine.port_r(*key) == pytest.approx(0.5, abs=0.03)


def test_baseline_not_poisoned_by_flood(engine):
    engine.set_port_pps(1, 1, 1000)
    for _ in range(10):
        engine.set_port_pps(1, 1, 100000)
    assert engine.baseline[(1, 1)] == pytest.approx(1000)


def test_negative_pps_ignored(engine):
    engine.set_port_pps(1, 1, -5)
    assert (1, 1) not in engine.port_pps


def test_effective_risk_and_endpoint_exemption(engine):
    engine.port_risk[(2, 2)] = 0.9
    engine.port_risk[(3, 1)] = 0.1
    engine.port_risk[(5, 2)] = 0.05
    engine.port_risk[(3, 2)] = 0.02
    nr = engine.all_node_risks()
    assert nr[3] == pytest.approx(0.1)
    # lien s5 -> s3 : s3 est la destination du flux, son risque nœud n'est pas imputé
    assert engine.effective_risk(5, 2, 3, 2, nr) == pytest.approx(0.1)
    assert engine.effective_risk(5, 2, 3, 2, nr, endpoints=(1, 3)) == pytest.approx(0.05)
    assert engine.effective_risk(2, 2, 3, 1, nr) == pytest.approx(0.9)


def test_explain_contributions_sum_to_raw_score(params):
    eng = RiskEngine(params, scorer=FixedIF(0.5))
    key = (2, 4)
    eng.set_port_pps(*key, 1000)
    eng.update(2.0, [key])
    eng.set_port_pps(*key, 50000)
    eng.set_syn_in(2, 4, 500)
    eng.update(2.0, [key])
    ex = eng.explain(*key)
    assert sum(ex["contributions"].values()) == pytest.approx(ex["r_brut"], abs=1e-3)
    assert ex["contributions"]["isolation_forest"] == pytest.approx(0.2)
    assert not ex["degraded"]
    assert set(ex["indicators"]) == set(re_.INDICATORS)


def test_explain_without_activity(engine):
    ex = engine.explain(9, 9)
    assert ex["degraded"]
    assert "bias" in ex["contributions"]


def test_degraded_mode_when_if_fails(params):
    class Broken:
        available = True

        def score(self, z):
            raise RuntimeError("boom")

    eng = RiskEngine(params, scorer=Broken())
    r, r_rule, r_if = eng.raw_score(np.zeros(5))
    assert r_if is None and r == r_rule


def test_isolation_forest_separates_attack():
    sc = IsolationForestScorer(seed=1)
    assert sc.available
    assert sc.score([0.2, 0.0, 0.0, 0.0, 0.0]) < 0.3
    assert sc.score([1.0, 1.0, 1.0, 1.0, 1.0]) > 0.7


def test_isolation_forest_save_and_load(tmp_path):
    sc = IsolationForestScorer(seed=1)
    path = str(tmp_path / "if.joblib")
    sc.save(path)
    sc2 = IsolationForestScorer(model_path=path)
    z = [0.9, 0.9, 0.2, 0.9, 0.9]
    assert sc2.score(z) == pytest.approx(sc.score(z))


def test_unavailable_scorer_raises():
    sc = IsolationForestScorer.__new__(IsolationForestScorer)
    sc.available = False
    with pytest.raises(RuntimeError):
        sc.score([0] * 5)


def test_forget_and_reset(engine):
    engine.set_port_pps(1, 1, 10)
    engine.on_packet_in(1, 1)
    engine.update(2.0, [(1, 1)])
    engine.forget_port(1, 1)
    assert (1, 1) not in engine.port_risk
    engine.port_risk[(2, 2)] = 0.4
    engine.reset()
    assert engine.all_node_risks() == {}
    assert math.isclose(engine.node_risk(2), 0.0)
