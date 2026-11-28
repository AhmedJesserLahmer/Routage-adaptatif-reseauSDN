"""API REST d'administration (§6.8) – base /api/v1, JSON UTF-8.

Les routes d'écriture (PUT, POST) exigent « Authorization: Bearer <jeton> » ;
toute requête refusée est journalisée (événement auth_denied).
Le tableau de bord web est servi sous /ui/.
"""
import hmac
import json
import math
import mimetypes
import os
import time

from ryu.app.wsgi import ControllerBase, Response, route

from riskrouter.config import ParamError, STRATEGIES
from riskrouter.model import parse_link_id, sw_name

API = "/api/v1"
NAME = "risk_router_api"
WEB_DIR = os.environ.get("RISK_WEB_DIR",
                         os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "web"))


def _clean(obj):
    """Remplace inf/NaN (non JSON) par None."""
    if isinstance(obj, float):
        return obj if math.isfinite(obj) else None
    if isinstance(obj, dict):
        return {k: _clean(v) for k, v in obj.items()}
    if isinstance(obj, (list, tuple)):
        return [_clean(v) for v in obj]
    return obj


def json_response(body, status=200):
    return Response(status=status, content_type="application/json", charset="utf-8",
                    body=json.dumps(_clean(body), ensure_ascii=False).encode("utf-8"),
                    headerlist=[("Cache-Control", "no-store")])


def error(status, code, detail):
    return json_response({"error": code, "detail": detail}, status)


def no_content():
    return Response(status=204)


def register_rest_api(wsgi, app):
    wsgi.register(RiskRestController, {NAME: app})


class RiskRestController(ControllerBase):
    def __init__(self, req, link, data, **config):
        super(RiskRestController, self).__init__(req, link, data, **config)
        self.app = data[NAME]

    # --- authentification -----------------------------------------------------------
    def _authorized(self, req):
        header = req.headers.get("Authorization", "")
        ok = header.startswith("Bearer ") and \
            hmac.compare_digest(header[7:].strip().encode(), self.app.api_token.encode())
        if not ok:
            self.app.metrics.api_auth_failures.inc()
            self.app.journal.event("auth_denied", "%s %s depuis %s" % (
                req.method, req.path, req.remote_addr))
        return ok

    def _json_body(self, req):
        try:
            body = json.loads(req.body.decode("utf-8") or "null")
        except (ValueError, UnicodeDecodeError):
            raise ParamError("body must be valid JSON")
        if not isinstance(body, dict):
            raise ParamError("body must be a JSON object")
        return body

    # --- lecture ----------------------------------------------------------------------
    @route(NAME, API + "/health", methods=["GET"])
    def health(self, req, **kw):
        a = self.app
        return json_response({"status": "ok", "uptime_s": round(time.time() - a.started_at, 1),
                              "switches": len(a.datapaths), "links": len(a.paths.links),
                              "hosts": len(a.hosts), "flows": len(a.flows),
                              "strategy": a.params.strategy,
                              "isolation_forest": bool(getattr(a.risk.scorer, "available", False))})

    @route(NAME, API + "/topology", methods=["GET"])
    def topology(self, req, **kw):
        a = self.app
        nr = a.risk.all_node_risks()
        switches = [{"dpid": d, "name": sw_name(d), "ports": sorted(a.ports.get(d, {})),
                     "risk": round(nr.get(d, 0.0), 4)} for d in sorted(a.datapaths)]
        links = [a.link_view(st) for st in a.paths.links.values()]
        hosts = sorted((h.to_dict() for h in a.hosts.values()), key=lambda h: h["ip"])
        return json_response({"switches": switches, "links": links, "hosts": hosts})

    @route(NAME, API + "/links", methods=["GET"])
    def links(self, req, **kw):
        a = self.app
        return json_response({"t": time.time(), "strategy": a.params.strategy,
                              "r_max": a.params.r_max,
                              "links": [a.link_view(st) for st in a.paths.links.values()]})

    @route(NAME, API + "/links/{lid}/risk", methods=["GET"], requirements={"lid": r"[^/]+"})
    def link_risk(self, req, lid, **kw):
        a = self.app
        try:
            sd, sp, dd, dp = parse_link_id(lid)
        except ValueError as exc:
            return error(404, "not_found", str(exc))
        st = a.paths.links.get(lid)
        if st is None:
            return error(404, "not_found", "unknown link %s" % lid)
        worst = max((st.src, st.dst), key=lambda k: a.risk.port_r(*k))
        ex = a.risk.explain(*worst)
        r_eff = a.paths.r_eff(lid, a.access_switches())
        nr = a.risk.all_node_risks()
        return json_response({
            "link": lid, "t": time.time(),
            "r_brut": ex["r_brut"], "r_mem": round(a.risk.link_risk(sd, sp, dd, dp), 4),
            "r_eff": round(r_eff, 4),
            "node_risk": {sw_name(sd): round(nr.get(sd, 0.0), 4), sw_name(dd): round(nr.get(dd, 0.0), 4)},
            "explained_port": "%s:%d" % (sw_name(worst[0]), worst[1]),
            "contributions": ex["contributions"], "indicators": ex["indicators"],
            "weights": ex["weights"], "bias": ex["bias"], "r_rule": ex["r_rule"], "r_if": ex["r_if"],
            "degraded": ex["degraded"], "excluded": r_eff >= a.params.r_max,
        })

    @route(NAME, API + "/nodes", methods=["GET"])
    def nodes(self, req, **kw):
        a = self.app
        nr = a.risk.all_node_risks()
        out = []
        for d in sorted(a.datapaths):
            ports = [p for p in a.ports.get(d, {}) if (d, p) in a.risk.port_risk]
            worst = max(ports, key=lambda p: a.risk.port_r(d, p)) if ports else None
            out.append({"switch": sw_name(d), "risk": round(nr.get(d, 0.0), 4),
                        "worst_port": worst,
                        "explain": a.risk.explain(d, worst) if worst is not None else None})
        return json_response({"nodes": out})

    @route(NAME, API + "/flows", methods=["GET"])
    def flows(self, req, **kw):
        a = self.app
        show_all = req.GET.get("all") in ("1", "true")
        flows = [f for f in a.flows.values() if show_all or f.legit]
        flows.sort(key=lambda f: f.installed_at)
        return json_response({"count": len(a.flows),
                              "legit": sum(1 for f in a.flows.values() if f.legit),
                              "flows": [f.to_dict() for f in flows[:500]]})

    @route(NAME, API + "/paths", methods=["GET"])
    def paths(self, req, **kw):
        a = self.app
        src, dst = a.hosts.get(req.GET.get("src", "")), a.hosts.get(req.GET.get("dst", ""))
        if src is None or dst is None:
            return error(400, "invalid_param", "src and dst must be known host IPs")
        strategy = req.GET.get("strategy", a.params.strategy)
        if strategy not in STRATEGIES:
            return error(400, "invalid_param", "strategy must be one of hop, perf, risk")
        ps = a.paths.k_paths(src.dpid, dst.dpid, dst.port, strategy=strategy)
        return json_response({"src": src.ip, "dst": dst.ip, "strategy": strategy,
                              "paths": [p.to_dict() for p in ps]})

    @route(NAME, API + "/decisions", methods=["GET"])
    def decisions(self, req, **kw):
        since = req.GET.get("since", "0")
        try:
            since = float(since)
        except ValueError:
            return error(400, "invalid_param", "since must be a UNIX timestamp")
        return json_response({"since": since, "decisions": self.app.journal.decisions_since(since)})

    @route(NAME, API + "/events", methods=["GET"])
    def events(self, req, **kw):
        try:
            since = float(req.GET.get("since", "0"))
        except ValueError:
            return error(400, "invalid_param", "since must be a UNIX timestamp")
        return json_response({"events": self.app.journal.events(since)})

    @route(NAME, API + "/strategy", methods=["GET"])
    def get_strategy(self, req, **kw):
        return json_response({"strategy": self.app.params.strategy, "available": list(STRATEGIES)})

    @route(NAME, API + "/params", methods=["GET"])
    def get_params(self, req, **kw):
        p = self.app.params.as_dict()
        return json_response(p)

    # --- écriture (authentifiée) ------------------------------------------------------
    @route(NAME, API + "/strategy", methods=["PUT"])
    def put_strategy(self, req, **kw):
        if not self._authorized(req):
            return error(401, "unauthorized", "missing or invalid bearer token")
        try:
            body = self._json_body(req)
            s = body.get("strategy")
            if s not in STRATEGIES:
                raise ParamError("strategy must be one of hop, perf, risk")
            self.app.set_strategy(s)
        except ParamError as exc:
            return error(400, "invalid_param", str(exc))
        return no_content()

    @route(NAME, API + "/params", methods=["PUT"])
    def put_params(self, req, **kw):
        if not self._authorized(req):
            return error(401, "unauthorized", "missing or invalid bearer token")
        try:
            changes = self.app.params.update(self._json_body(req))
        except ParamError as exc:
            return error(400, "invalid_param", str(exc))
        self.app.journal.event("params", json.dumps(changes))
        return no_content()

    @route(NAME, API + "/reset", methods=["POST"])
    def reset(self, req, **kw):
        if not self._authorized(req):
            return error(401, "unauthorized", "missing or invalid bearer token")
        self.app.reset_state()
        return no_content()

    # --- tableau de bord web -----------------------------------------------------------
    @route(NAME, "/", methods=["GET"])
    def root(self, req, **kw):
        return Response(status=302, headerlist=[("Location", "/ui/")])

    @route(NAME, "/ui/", methods=["GET"])
    def ui_index(self, req, **kw):
        return self._static("index.html")

    @route(NAME, "/ui/{filename}", methods=["GET"], requirements={"filename": r"[A-Za-z0-9_.-]+"})
    def ui_file(self, req, filename, **kw):
        return self._static(filename)

    def _static(self, filename):
        path = os.path.realpath(os.path.join(WEB_DIR, filename))
        if not path.startswith(os.path.realpath(WEB_DIR)) or not os.path.isfile(path):
            return error(404, "not_found", filename)
        ctype = mimetypes.guess_type(path)[0] or "application/octet-stream"
        with open(path, "rb") as fh:
            body = fh.read()
        kwargs = {"charset": "utf-8"} if ctype.startswith("text/") or ctype.endswith("javascript") else {}
        return Response(status=200, content_type=ctype, body=body, **kwargs)
