"""Paramètres de conception (table 6.1) avec validation pour l'API PUT /params."""
import copy
import json
import os
import threading

STRATEGIES = ("hop", "perf", "risk")

DEFAULTS = {
    "period_s": 2.0,
    "strategy": "risk",
    "alpha": 0.5, "beta": 0.3, "gamma": 0.2,
    "d_ref_ms": 10.0, "p_ref": 0.01,
    "kappa": 4.0, "r_max": 0.8, "half_life_s": 60.0,
    "theta": 0.15, "t_dwell_s": 10.0,
    "k_paths": 3, "idle_timeout_s": 30,
    "rule_weight": 0.6, "if_weight": 0.4,
    "weights": [3.0, 3.0, 2.0, 2.0, 2.0], "bias": 4.0,
    "probes_per_tick": 10, "probe_window_ticks": 10,
    "packet_in_meter_pps": 200,
    "control_channel_mbps": 100.0,
    "link_capacity_mbps": {},
}

# paramètres modifiables à chaud par l'API : nom -> (min, max)
TUNABLE = {
    "kappa": (0.0, 100.0),
    "r_max": (0.0, 1.0),
    "half_life_s": (1.0, 3600.0),
    "theta": (0.0, 1.0),
    "t_dwell_s": (0.0, 600.0),
    "alpha": (0.0, 10.0),
    "beta": (0.0, 10.0),
    "gamma": (0.0, 10.0),
}


class ParamError(ValueError):
    """Paramètre invalide (code d'erreur API invalid_param)."""


class Params:
    """Conteneur thread-safe des paramètres du contrôleur."""

    def __init__(self, values=None):
        self._lock = threading.Lock()
        self._v = copy.deepcopy(DEFAULTS)
        if values:
            self._v.update(values)
        if self._v["strategy"] not in STRATEGIES:
            raise ParamError("strategy must be one of %s" % ", ".join(STRATEGIES))

    @classmethod
    def load(cls, path=None):
        path = path or os.environ.get("RISK_CONFIG")
        values = {}
        if path and os.path.exists(path):
            with open(path) as fh:
                values = json.load(fh)
        env_strategy = os.environ.get("RISK_STRATEGY")
        if env_strategy:
            values["strategy"] = env_strategy
        return cls(values)

    def __getattr__(self, name):
        if name.startswith("_"):
            raise AttributeError(name)
        try:
            return self._v[name]
        except KeyError:
            raise AttributeError(name)

    def as_dict(self):
        with self._lock:
            return copy.deepcopy(self._v)

    def set_strategy(self, strategy):
        if strategy not in STRATEGIES:
            raise ParamError("strategy must be one of %s" % ", ".join(STRATEGIES))
        with self._lock:
            self._v["strategy"] = strategy

    def update(self, changes):
        """Valide puis applique atomiquement un dictionnaire de changements."""
        if not isinstance(changes, dict) or not changes:
            raise ParamError("body must be a non-empty JSON object")
        clean = {}
        for key, value in changes.items():
            if key not in TUNABLE:
                raise ParamError("unknown or read-only parameter: %s" % key)
            if isinstance(value, bool) or not isinstance(value, (int, float)):
                raise ParamError("%s must be a number" % key)
            lo, hi = TUNABLE[key]
            if not lo <= value <= hi:
                raise ParamError("%s must be in [%g, %g]" % (key, lo, hi))
            clean[key] = float(value)
        with self._lock:
            self._v.update(clean)
        return clean

    def capacity(self, a, b, default=100.0):
        caps = self._v.get("link_capacity_mbps", {})
        return float(caps.get("%s-%s" % (a, b), caps.get("%s-%s" % (b, a), default)))
