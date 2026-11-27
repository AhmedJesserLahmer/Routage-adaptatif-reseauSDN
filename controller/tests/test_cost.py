import math

import pytest

from riskrouter import cost


def test_perf_cost_nominal_link():
    # 5 ms, lien vide, sans pertes : 0,5 * 5/10 = 0,25
    assert cost.perf_cost(5, 100, 100, 0) == pytest.approx(0.25)


def test_perf_cost_all_terms():
    # 20 ms, 50 % de charge, 2 % de pertes
    c = cost.perf_cost(20, 50, 100, 0.02)
    assert c == pytest.approx(0.5 * 2 + 0.3 * 0.5 + 0.2 * 2)


def test_perf_cost_clamps_inputs():
    assert cost.perf_cost(-3, 200, 100, -1) == pytest.approx(0.0)
    assert cost.perf_cost(0, -5, 100, 2) == pytest.approx(0.3 + 0.2 * 100)


def test_decay_half_life():
    r = cost.decay(1.0, 0.0, 60.0, half_life_s=60.0)
    assert r == pytest.approx(0.5)


def test_decay_new_observation_dominates():
    assert cost.decay(0.3, 0.9, 2.0) == pytest.approx(0.9)


def test_time_to_fall_matches_design():
    # §5.4 : T1/2 log2 5 ≈ 139 s
    assert cost.time_to_fall(1.0, 0.2, 60.0) == pytest.approx(60 * math.log2(5))
    assert cost.time_to_fall(0.1, 0.2) == 0.0


def test_total_cost_multiplicative_and_exclusion():
    assert cost.total_cost(2.0, 0.0) == pytest.approx(2.0)
    assert cost.total_cost(2.0, 0.5, kappa=4) == pytest.approx(6.0)
    assert math.isinf(cost.total_cost(2.0, 0.8, r_max=0.8))


def test_should_reroute_requires_gain_and_dwell():
    assert cost.should_reroute(0.8, 1.0, now=100, last_change=0, theta=0.15)
    assert not cost.should_reroute(0.9, 1.0, now=100, last_change=0, theta=0.15)
    assert not cost.should_reroute(0.1, 1.0, now=5, last_change=0, t_dwell_s=10)
    assert cost.should_reroute(5.0, 1.0, now=5, last_change=0, force=True)


def test_should_reroute_from_excluded_path():
    assert cost.should_reroute(3.0, math.inf, now=100, last_change=0)
    assert not cost.should_reroute(math.inf, math.inf, now=100, last_change=0)


def test_relative_gain():
    assert cost.relative_gain(0.5, 1.0) == pytest.approx(0.5)
    assert cost.relative_gain(1.0, math.inf) == 1.0
    assert cost.relative_gain(math.inf, math.inf) == 0.0
    assert cost.relative_gain(1.0, 0.0) == 0.0
