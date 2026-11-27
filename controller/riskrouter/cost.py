"""Modèle de coût (§5.1, §5.4, §5.5) – fonctions pures, testées unitairement."""
import math


def perf_cost(delay_ms, avail_mbps, capacity_mbps, loss,
              alpha=0.5, beta=0.3, gamma=0.2, d_ref_ms=10.0, p_ref=0.01):
    """Éq. 5.1 : C_perf = α d/d_ref + β (1 - B_dispo/B_cap) + γ p/p_ref."""
    delay_ms = max(0.0, float(delay_ms))
    cap = max(1e-9, float(capacity_mbps))
    util = 1.0 - min(max(float(avail_mbps), 0.0), cap) / cap
    loss = min(max(float(loss), 0.0), 1.0)
    return alpha * delay_ms / d_ref_ms + beta * util + gamma * loss / p_ref


def decay_lambda(half_life_s):
    return math.log(2) / float(half_life_s)


def decay(prev, observed, dt, half_life_s=60.0):
    """Éq. 5.3 : R(t) = max(r(t), R(t-Δt) e^{-λΔt})."""
    return max(float(observed), float(prev) * math.exp(-decay_lambda(half_life_s) * dt))


def time_to_fall(r0, target, half_life_s=60.0):
    """Temps pour passer de r0 à target sans nouvelle alerte (≈139 s pour 1 -> 0,2)."""
    if r0 <= target:
        return 0.0
    return half_life_s * math.log2(r0 / target)


def total_cost(c_perf, r_eff, kappa=4.0, r_max=0.8):
    """Éq. 5.4 : coût multiplicatif, +inf si le lien est exclu (R_eff >= R_max)."""
    if r_eff >= r_max:
        return math.inf
    return c_perf * (1.0 + kappa * r_eff)


def should_reroute(cost_new, cost_cur, now, last_change, theta=0.15, t_dwell_s=10.0,
                   force=False):
    """Éq. 5.5 + hystérésis : gain relatif > θ et dernier changement > T_dwell."""
    if force:
        return True
    if now - last_change <= t_dwell_s:
        return False
    if math.isinf(cost_cur):
        return not math.isinf(cost_new)
    return cost_new < (1.0 - theta) * cost_cur


def relative_gain(cost_new, cost_cur):
    if math.isinf(cost_cur):
        return 1.0 if not math.isinf(cost_new) else 0.0
    if cost_cur <= 0:
        return 0.0
    return (cost_cur - cost_new) / cost_cur
