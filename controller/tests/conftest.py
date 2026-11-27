import os
import sys

import pytest

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from riskrouter.config import Params  # noqa: E402
from riskrouter.model import LinkState  # noqa: E402
from riskrouter.path_computer import PathComputer  # noqa: E402
from riskrouter.risk_engine import RiskEngine  # noqa: E402

# Topologie du dossier de conception : (a, port_a, b, port_b, capacité, délai)
TOPO = [
    (1, 1, 2, 1, 100, 5), (2, 2, 3, 1, 100, 5), (1, 2, 4, 1, 100, 8),
    (4, 2, 5, 1, 100, 8), (5, 2, 3, 2, 100, 8), (2, 3, 5, 3, 50, 10),
    (6, 1, 2, 4, 100, 2),
]


class NoIF:
    """Isolation Forest désactivé (tests déterministes de la partie règle)."""
    available = False


class FixedIF:
    available = True

    def __init__(self, value):
        self.value = value

    def score(self, z):
        return self.value


@pytest.fixture
def params():
    return Params()


@pytest.fixture
def engine(params):
    return RiskEngine(params, scorer=NoIF())


def build_pc(params, engine=None):
    pc = PathComputer(params, engine)
    for a, pa, b, pb, cap, d in TOPO:
        for (s, sp, t, tp) in ((a, pa, b, pb), (b, pb, a, pa)):
            pc.add_link(LinkState(src=(s, sp), dst=(t, tp), capacity_mbps=cap,
                                  avail_mbps=cap, delay_ms=d))
    return pc


@pytest.fixture
def pc(params, engine):
    return build_pc(params, engine)
