"""Persistance SQLite (MLD / MPD, §6.7) : journal horodaté des décisions et campagnes."""
import json
import logging
import os
import sqlite3
import threading
import time

LOG = logging.getLogger("riskrouter.journal")

SCHEMA = """
CREATE TABLE IF NOT EXISTS commutateur (
  dpid INTEGER PRIMARY KEY, nom TEXT NOT NULL);
CREATE TABLE IF NOT EXISTS port (
  dpid INTEGER NOT NULL REFERENCES commutateur(dpid), port_no INTEGER NOT NULL,
  mac TEXT, capacite_mbps REAL, PRIMARY KEY (dpid, port_no));
CREATE TABLE IF NOT EXISTS hote (
  mac TEXT PRIMARY KEY, ip TEXT NOT NULL, nom TEXT,
  dpid INTEGER, port_no INTEGER, FOREIGN KEY (dpid, port_no) REFERENCES port(dpid, port_no));
CREATE TABLE IF NOT EXISTS lien (
  id_lien TEXT PRIMARY KEY,
  src_dpid INTEGER NOT NULL, src_port INTEGER NOT NULL,
  dst_dpid INTEGER NOT NULL, dst_port INTEGER NOT NULL,
  delai_nominal_ms REAL);
CREATE TABLE IF NOT EXISTS mesure (
  id_lien TEXT NOT NULL REFERENCES lien(id_lien), t REAL NOT NULL,
  delai_ms REAL, bp_dispo_mbps REAL, pertes REAL, PRIMARY KEY (id_lien, t));
CREATE TABLE IF NOT EXISTS score_risque (
  id_lien TEXT NOT NULL REFERENCES lien(id_lien),
  t REAL NOT NULL,
  r_brut REAL CHECK (r_brut BETWEEN 0 AND 1),
  r_mem REAL CHECK (r_mem BETWEEN 0 AND 1),
  detail_json TEXT,
  PRIMARY KEY (id_lien, t));
CREATE TABLE IF NOT EXISTS chemin (
  id_chemin INTEGER PRIMARY KEY, cout REAL, t_install REAL NOT NULL, label TEXT);
CREATE TABLE IF NOT EXISTS chemin_lien (
  id_chemin INTEGER NOT NULL REFERENCES chemin(id_chemin), ordre INTEGER NOT NULL,
  id_lien TEXT NOT NULL, PRIMARY KEY (id_chemin, ordre));
CREATE TABLE IF NOT EXISTS flux (
  id_flux TEXT PRIMARY KEY, ip_src TEXT NOT NULL, ip_dst TEXT NOT NULL,
  proto INTEGER, id_chemin INTEGER REFERENCES chemin(id_chemin));
CREATE TABLE IF NOT EXISTS decision (
  id_flux TEXT NOT NULL REFERENCES flux(id_flux),
  t REAL NOT NULL,
  ancien_chemin INTEGER REFERENCES chemin(id_chemin),
  nouveau_chemin INTEGER NOT NULL REFERENCES chemin(id_chemin),
  gain REAL,
  motif TEXT CHECK (motif IN ('risque', 'performance', 'panne')),
  strategie TEXT,
  PRIMARY KEY (id_flux, t));
CREATE TABLE IF NOT EXISTS evenement (
  t REAL NOT NULL, code TEXT NOT NULL, detail TEXT);
CREATE INDEX IF NOT EXISTS idx_score_t ON score_risque(t);
CREATE INDEX IF NOT EXISTS idx_decision_t ON decision(t);
"""


class Journal:
    def __init__(self, path=None):
        path = path or os.environ.get("RISK_DB", ":memory:")
        if path != ":memory:":
            os.makedirs(os.path.dirname(path) or ".", exist_ok=True)
        self.db_path = path
        self.lock = threading.Lock()
        self.db = sqlite3.connect(path, check_same_thread=False, isolation_level=None)
        self.db.execute("PRAGMA journal_mode=WAL" if path != ":memory:" else "PRAGMA journal_mode=MEMORY")
        self.db.execute("PRAGMA synchronous=NORMAL")
        self.db.executescript(SCHEMA)
        self.decision_cache = []   # décisions récentes (accès rapide pour l'API)

    def _exec(self, sql, args=()):
        with self.lock:
            return self.db.execute(sql, args)

    def _many(self, sql, rows):
        if not rows:
            return
        with self.lock:
            self.db.execute("BEGIN")
            try:
                self.db.executemany(sql, rows)
                self.db.execute("COMMIT")
            except Exception:
                self.db.execute("ROLLBACK")
                raise

    # --- inventaire --------------------------------------------------------------
    def switch(self, dpid):
        self._exec("INSERT OR IGNORE INTO commutateur VALUES (?, ?)", (dpid, "s%d" % dpid))

    def ports(self, dpid, ports):
        self._many("INSERT OR REPLACE INTO port VALUES (?, ?, ?, ?)",
                   [(dpid, p, mac, cap) for p, mac, cap in ports])

    def host(self, mac, ip, dpid, port, name=None):
        self._exec("INSERT OR REPLACE INTO hote VALUES (?, ?, ?, ?, ?)", (mac, ip, name, dpid, port))

    def link(self, st):
        self._exec("INSERT OR IGNORE INTO lien VALUES (?, ?, ?, ?, ?, ?)",
                   (st.id, st.src[0], st.src[1], st.dst[0], st.dst[1], st.nominal_delay_ms))

    # --- séries ------------------------------------------------------------------
    def measures(self, t, states):
        self._many("INSERT OR REPLACE INTO mesure VALUES (?, ?, ?, ?, ?)",
                   [(s.id, t, s.delay_ms, s.avail_mbps, s.loss) for s in states])

    def scores(self, t, rows):
        """rows : [(id_lien, r_brut, r_mem, detail_dict)]"""
        self._many("INSERT OR REPLACE INTO score_risque VALUES (?, ?, ?, ?, ?)",
                   [(lid, t, min(max(rb, 0.0), 1.0), min(max(rm, 0.0), 1.0),
                     json.dumps(d, separators=(",", ":"))) for lid, rb, rm, d in rows])

    # --- chemins, flux, décisions --------------------------------------------------
    def path(self, path, t):
        with self.lock:
            cur = self.db.execute("INSERT INTO chemin (cout, t_install, label) VALUES (?, ?, ?)",
                                  (None if path.cost == float("inf") else path.cost, t, path.label()))
            pid = cur.lastrowid
            self.db.executemany("INSERT INTO chemin_lien VALUES (?, ?, ?)",
                                [(pid, i, lid) for i, lid in enumerate(path.links)])
        return pid

    def flow(self, flow, path_id):
        self._exec("INSERT OR REPLACE INTO flux VALUES (?, ?, ?, ?, ?)",
                   (flow.flow_id, flow.ip_src, flow.ip_dst, flow.proto, path_id))

    def decision(self, flow, t, old_id, new_id, gain, motif, strategy, old_label, new_label):
        self._exec("INSERT OR REPLACE INTO decision VALUES (?, ?, ?, ?, ?, ?, ?)",
                   (flow.flow_id, t, old_id, new_id, gain, motif, strategy))
        self._exec("UPDATE flux SET id_chemin=? WHERE id_flux=?", (new_id, flow.flow_id))
        rec = {"t": t, "flow": flow.flow_id, "old_path": old_label, "new_path": new_label,
               "gain": None if gain is None else round(gain, 4), "motif": motif,
               "strategy": strategy}
        self.decision_cache.append(rec)
        del self.decision_cache[:-2000]
        return rec

    def decisions_since(self, since):
        return [d for d in self.decision_cache if d["t"] >= since]

    def event(self, code, detail="", t=None):
        t = t or time.time()
        LOG.info("[%s] %s", code, detail)
        try:
            self._exec("INSERT INTO evenement VALUES (?, ?, ?)", (t, code, str(detail)[:500]))
        except sqlite3.Error as exc:  # pragma: no cover
            LOG.error("journal: %s", exc)

    def events(self, since=0.0, limit=200):
        cur = self._exec("SELECT t, code, detail FROM evenement WHERE t >= ? ORDER BY t DESC LIMIT ?",
                         (since, limit))
        return [{"t": t, "code": c, "detail": d} for t, c, d in cur.fetchall()]

    def purge_series(self):
        with self.lock:
            self.db.execute("DELETE FROM mesure")
            self.db.execute("DELETE FROM score_risque")
        self.decision_cache.clear()
