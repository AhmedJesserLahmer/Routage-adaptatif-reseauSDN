import json

import pytest

from riskrouter.config import ParamError, Params
from riskrouter.journal import Journal
from riskrouter.model import FlowEntry, LinkState, Path, parse_link_id


def test_params_defaults_and_update():
    p = Params()
    assert p.kappa == 4.0 and p.r_max == 0.8 and p.half_life_s == 60.0
    assert p.update({"kappa": 2, "theta": 0.2}) == {"kappa": 2.0, "theta": 0.2}
    assert p.kappa == 2.0


@pytest.mark.parametrize("bad", [
    {"kappa": -1}, {"r_max": 1.5}, {"unknown": 1}, {"kappa": "x"}, {"kappa": True}, {}, [],
])
def test_params_invalid(bad):
    p = Params()
    with pytest.raises(ParamError):
        p.update(bad)
    assert p.kappa == 4.0   # configuration inchangée


def test_strategy_validation():
    p = Params()
    p.set_strategy("hop")
    assert p.strategy == "hop"
    with pytest.raises(ParamError):
        p.set_strategy("ospf")
    with pytest.raises(ParamError):
        Params({"strategy": "bad"})


def test_params_load_file_and_env(tmp_path, monkeypatch):
    f = tmp_path / "p.json"
    f.write_text(json.dumps({"kappa": 7.0, "link_capacity_mbps": {"s2-s5": 50}}))
    monkeypatch.setenv("RISK_STRATEGY", "perf")
    p = Params.load(str(f))
    assert p.kappa == 7.0 and p.strategy == "perf"
    assert p.capacity("s5", "s2") == 50.0 and p.capacity("s1", "s2") == 100.0
    assert "kappa" in p.as_dict()
    with pytest.raises(AttributeError):
        p.nope


def test_parse_link_id():
    assert parse_link_id("s2:3-s3:1") == (2, 3, 3, 1)
    for bad in ("x", "s2:3", "a2:3-s3:1", None):
        with pytest.raises(ValueError):
            parse_link_id(bad)


def _flow(path):
    return FlowEntry("10.11.0.11->10.11.0.100", "10.11.0.11", "10.11.0.100", 6, 1, 3, 9,
                     path, 100, 1.0, 1.0)


def test_journal_roundtrip():
    j = Journal(":memory:")
    j.switch(1)
    j.ports(1, [(1, "aa", 100.0)])
    j.host("00:00:00:00:00:0b", "10.11.0.11", 1, 1, "h1")
    st = LinkState(src=(1, 1), dst=(2, 1), delay_ms=5.0)
    j.link(st)
    j.measures(10.0, [st])
    j.scores(10.0, [(st.id, 1.2, 0.5, {"z1": 0.1})])   # r_brut borné dans [0, 1]
    p_old = Path(hops=[(1, 1), (2, 2), (3, 9)], links=["s1:1-s2:1", "s2:2-s3:1"], cost=0.5)
    p_new = Path(hops=[(1, 2), (4, 2), (5, 2), (3, 9)], links=["a", "b", "c"], cost=float("inf"))
    old_id = j.path(p_old, 10.0)
    f = _flow(p_old)
    j.flow(f, old_id)
    new_id = j.path(p_new, 12.0)
    rec = j.decision(f, 12.0, old_id, new_id, 0.4, "risque", "risk", p_old.label(), p_new.label())
    assert rec["new_path"] == "s1-s4-s5-s3"
    assert j.decisions_since(11.0) == [rec] and j.decisions_since(13.0) == []
    j.event("test", "détail")
    assert j.events()[0]["code"] == "test"
    row = j.db.execute("SELECT r_brut FROM score_risque").fetchone()
    assert row[0] == 1.0
    j.purge_series()
    assert j.db.execute("SELECT COUNT(*) FROM mesure").fetchone()[0] == 0


def test_journal_rejects_bad_motif():
    import sqlite3
    j = Journal(":memory:")
    with pytest.raises(sqlite3.IntegrityError):
        j.db.execute("INSERT INTO decision VALUES ('f', 1, NULL, 1, 0, 'autre', 'risk')")


def test_journal_on_disk(tmp_path):
    j = Journal(str(tmp_path / "sub" / "journal.db"))
    j.event("x")
    assert (tmp_path / "sub" / "journal.db").exists()
