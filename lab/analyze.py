#!/usr/bin/env python3
"""Analyse des campagnes : indicateurs de la table 8.2, moyennes et IC à 95 %, figures.

Usage : python3 analyze.py [--raw /results/raw] [--out /results]
Sorties : summary.csv, summary.json, tables LaTeX (tables.tex) et figures PNG/PDF.
"""
import argparse
import csv
import glob
import json
import math
import os
from collections import defaultdict

import numpy as np

STRATS = ["hop", "perf", "risk"]
LABEL = {"hop": "S1 hop-count", "perf": "S2 performance", "risk": "S3 risque"}
# Figures en noir et gris (impression monochrome) : styles de trait et trames au lieu de couleurs.
LINE = {"hop": {"color": "0.55", "ls": "-"}, "perf": {"color": "0.25", "ls": "--"}, "risk": {"color": "k", "ls": "-"}}
BAR = {"hop": {"color": "white", "edgecolor": "k"}, "perf": {"color": "0.7", "edgecolor": "k", "hatch": "////"},
       "risk": {"color": "0.15", "edgecolor": "k"}}
H1, H2, H3, SRV = "10.11.0.11", "10.11.0.12", "10.11.0.13", "10.11.0.100"
T95 = {1: 12.706, 2: 4.303, 3: 3.182, 4: 2.776, 5: 2.571, 6: 2.447, 7: 2.365, 8: 2.306, 9: 2.262}


def mean_ci(vals):
    v = [x for x in vals if x is not None and not (isinstance(x, float) and math.isnan(x))]
    if not v:
        return None, None, 0
    m = float(np.mean(v))
    if len(v) < 2:
        return m, 0.0, len(v)
    return m, T95.get(len(v) - 1, 1.96) * float(np.std(v, ddof=1)) / math.sqrt(len(v)), len(v)


def window(run):
    """Fenêtre perturbée [début+8 s, fin] et fenêtre de référence [5 s, début)."""
    ev = run["events"]
    if "attack_start" in ev:
        a, b = ev["attack_start"], ev["attack_stop"]
    elif "degrade" in ev:
        a, b = ev["degrade"], run["duration"]
    else:
        return (5, run["duration"]), (5, run["duration"])
    return (5, a), (a + 8, b)


def series_mean(ivs, lo, hi, key="mbps"):
    v = [x[key] for x in ivs if lo <= x["t"] < hi and x.get(key) is not None]
    return float(np.mean(v)) if v else None


def first_time(timeline, pred, after):
    for s in timeline:
        if "node_risk" in s and s["t"] >= after and pred(s):
            return s["t"]
    return None


def max_changes_per_10s(decisions):
    per = defaultdict(list)
    for d in decisions:
        per[d["flow"]].append(d["t"])
    best = 0
    for ts in per.values():
        ts.sort()
        j = 0
        for i in range(len(ts)):
            while ts[i] - ts[j] > 10.0:
                j += 1
            best = max(best, i - j + 1)
    return best


def metrics(run):
    t0 = run["t0"]
    r_max = run.get("params", {}).get("r_max", 0.8)
    (p0, p1), (w0, w1) = window(run)
    m = {"scenario": run["scenario"], "strategy": run["strategy"], "rep": run["rep"]}
    tput = []
    for h in ("h1", "h2", "h3"):
        ivs = run["iperf"][h]["intervals"]
        pre, dur = series_mean(ivs, p0, p1), series_mean(ivs, w0, w1)
        m["tput_%s" % h] = dur
        m["ratio_%s" % h] = (dur / pre) if pre and dur is not None else None
        tput.append(m["ratio_%s" % h])
    m["tput_ratio"] = float(np.mean([x for x in tput if x is not None])) if any(tput) else None
    m["udp_loss"] = series_mean(run["iperf"]["h2"]["intervals"], w0, w1, "lost_pct")
    pings = run["ping"]
    pre = [p["rtt"] for p in pings if p0 <= p["ts"] - t0 < p1]
    dur = [p["rtt"] for p in pings if w0 <= p["ts"] - t0 < w1]
    m["rtt_pre"] = float(np.mean(pre)) if pre else None
    m["rtt"] = float(np.mean(dur)) if dur else None
    m["rtt_increase"] = (m["rtt"] / m["rtt_pre"] - 1) if pre and dur else None
    sent = int(run["duration"] / 0.2)
    m["ping_loss"] = 1 - len(pings) / float(sent) if sent else None
    http = run["http"]
    m["availability"] = sum(1 for x in http if x["ok"]) / float(len(http)) if http else None
    m["overhead"] = (run["of_bytes"] * 8 / (run["duration"] + 5) / 100e6) if run.get("of_bytes") else None
    m["of_msgs_per_s"] = (run["of_messages"] / (run["duration"] + 5)) if run.get("of_messages") else None
    m["max_changes_10s"] = max_changes_per_10s(run["decisions"])
    m["n_decisions"] = len(run["decisions"])
    ev = run["events"]
    tl = run["timeline"]
    if "attack_start" in ev:
        a, b = ev["attack_start"], ev["attack_stop"]
        det = first_time(tl, lambda s: s["node_risk"].get("s2", 0) >= r_max, a)
        m["detection_s"] = det - a if det is not None else None
        react = [d["t"] - t0 - a for d in run["decisions"]
                 if d["flow"] == "%s->%s" % (H1, SRV) and d["t"] - t0 >= a]
        m["reaction_s"] = min(react) if react else None
        rec = first_time(tl, lambda s: s["node_risk"].get("s2", 1) < 0.2, b)
        m["recovery_s"] = rec - b if rec is not None else None
        back = [d["t"] - t0 - b for d in run["decisions"]
                if d["flow"] == "%s->%s" % (H1, SRV) and d["t"] - t0 >= b and d["new_path"] == "s1-s2-s3"]
        m["return_s"] = min(back) if back else None
    if "degrade" in ev:
        react = [d["t"] - t0 - ev["degrade"] for d in run["decisions"]
                 if d["flow"] == "%s->%s" % (H1, SRV) and d["t"] - t0 >= ev["degrade"]]
        m["reaction_s"] = min(react) if react else None
    return m


KEYS = ["tput_ratio", "ratio_h1", "ratio_h2", "udp_loss", "rtt", "rtt_increase", "availability",
        "detection_s", "reaction_s", "recovery_s", "return_s", "overhead", "of_msgs_per_s",
        "max_changes_10s", "n_decisions", "ping_loss"]


def aggregate(rows):
    groups = defaultdict(list)
    for r in rows:
        groups[(r["scenario"], r["strategy"])].append(r)
    out = []
    for (sc, st), rs in sorted(groups.items()):
        rec = {"scenario": sc, "strategy": st, "n": len(rs)}
        for k in KEYS:
            m, ci, n = mean_ci([r.get(k) for r in rs])
            rec[k], rec[k + "_ci"], rec[k + "_n"] = m, ci, n
        out.append(rec)
    return out


def fmt(m, ci, scale=1.0, d=1, pct=False):
    if m is None:
        return "--"
    s = ("%.*f" % (d, m * scale)).replace(".", "{,}")
    if ci:
        s += r" $\pm$ " + ("%.*f" % (d, ci * scale)).replace(".", "{,}")
    return s + (r"\,\%" if pct else "")


def latex_tables(agg, path):
    by = {(a["scenario"], a["strategy"]): a for a in agg}
    lines = [r"% Généré par lab/analyze.py – moyenne $\pm$ demi-largeur de l'IC à 95 %"]
    lines += [r"\begin{tabular}{llrrrrr}", r"\toprule",
              r"Scén. & Stratégie & Débit (\% réf.) & RTT (ms) & Pertes UDP (\%) & Dispo. HTTP (\%) & Reroutages \\",
              r"\midrule"]
    for sc in ("E0", "E1", "E2", "E3", "E4"):
        for st in STRATS:
            a = by.get((sc, st))
            if not a:
                continue
            lines.append("%s & %s & %s & %s & %s & %s & %s \\\\" % (
                sc, LABEL[st], fmt(a["tput_ratio"], a["tput_ratio_ci"], 100), fmt(a["rtt"], a["rtt_ci"]),
                fmt(a["udp_loss"], a["udp_loss_ci"], 1, 2), fmt(a["availability"], a["availability_ci"], 100),
                fmt(a["n_decisions"], a["n_decisions_ci"], 1, 1)))
        lines.append(r"\midrule" if sc != "E4" else r"\bottomrule")
    lines.append(r"\end{tabular}")
    lines.append("")
    lines += [r"\begin{tabular}{llrrrrr}", r"\toprule",
              r"Scén. & Stratégie & Détection (s) & Réaction (s) & $R<0{,}2$ (s) & Retour (s) & Contrôle (\%) \\",
              r"\midrule"]
    for sc in ("E1", "E2", "E3", "E4"):
        for st in STRATS:
            a = by.get((sc, st))
            if not a:
                continue
            lines.append("%s & %s & %s & %s & %s & %s & %s \\\\" % (
                sc, LABEL[st], fmt(a["detection_s"], a["detection_s_ci"]), fmt(a["reaction_s"], a["reaction_s_ci"]),
                fmt(a["recovery_s"], a["recovery_s_ci"], d=0), fmt(a["return_s"], a["return_s_ci"], d=0),
                fmt(a["overhead"], a["overhead_ci"], 100, 2)))
        lines.append(r"\midrule" if sc != "E4" else r"\bottomrule")
    lines.append(r"\end{tabular}")
    with open(path, "w") as fh:
        fh.write("\n".join(lines) + "\n")
    # deux fichiers séparés pour le rapport (un flottant par tableau)
    text = "\n".join(lines[1:])
    first, second = text.split("\n\n", 1)
    base = os.path.splitext(path)[0]
    for suffix, part in (("_perf", first), ("_time", second)):
        with open(base + suffix + ".tex", "w") as fh:
            fh.write(part.strip() + "\n")


def figures(runs, agg, outdir):
    import matplotlib
    matplotlib.use("Agg")
    import matplotlib.pyplot as plt
    plt.rcParams.update({"font.size": 7, "hatch.linewidth": .5, "axes.grid": True, "grid.alpha": .3, "figure.dpi": 150,
                         "axes.spines.top": False, "axes.spines.right": False})
    pick = {}
    for r in runs:
        k = (r["scenario"], r["strategy"])
        if k not in pick or r["rep"] < pick[k]["rep"]:
            pick[k] = r

    def shade(ax, run):
        ev = run["events"]
        if "attack_start" in ev:
            ax.axvspan(ev["attack_start"], ev["attack_stop"], color="0.88", lw=0)
        if "degrade" in ev:
            ax.axvspan(ev["degrade"], run["duration"], color="0.88", lw=0)
        if "link_fail" in ev:
            ax.axvline(ev["link_fail"], color="k", ls=":", lw=1)

    # Fig. débit de h1 et RTT sous E2 pour les trois stratégies
    for sc in ("E1", "E2", "E3"):
        if not all((sc, s) in pick for s in STRATS):
            continue
        fig, axes = plt.subplots(2, 1, figsize=(3.5, 3.3), sharex=True)
        for st in STRATS:
            run = pick[(sc, st)]
            ivs = run["iperf"]["h1"]["intervals"]
            axes[0].plot([x["t"] for x in ivs], [x["mbps"] for x in ivs], label=LABEL[st], lw=1.1, **LINE[st])
            p = run["ping"]
            axes[1].plot([x["ts"] - run["t0"] for x in p], [x["rtt"] for x in p], lw=.8, **LINE[st])
        shade(axes[0], pick[(sc, "risk")])
        shade(axes[1], pick[(sc, "risk")])
        axes[0].set_ylabel("Débit h1 (Mbit/s)")
        axes[1].set_ylabel("RTT h1→srv (ms)")
        axes[1].set_yscale("log")
        axes[1].set_xlabel("Temps (s)")
        axes[0].legend(loc="lower center", bbox_to_anchor=(0.5, 1.0), ncol=3, fontsize=6.5, frameon=False, handlelength=2.2)
        fig.tight_layout()
        for ext in ("png", "pdf"):
            fig.savefig(os.path.join(outdir, "fig_%s_timeseries.%s" % (sc.lower(), ext)))
        plt.close(fig)

    # Fig. risque de s2 et décroissance (E4, S3)
    if ("E4", "risk") in pick:
        run = pick[("E4", "risk")]
        tl = [s for s in run["timeline"] if "node_risk" in s]
        fig, ax = plt.subplots(figsize=(3.5, 2.3))
        for sw, st in (("s2", {"color": "k", "ls": "-", "lw": 1.3}), ("s6", {"color": "0.45", "ls": "-", "lw": 1.1}),
                       ("s5", {"color": "k", "ls": "-.", "lw": .9}), ("s1", {"color": "0.55", "ls": ":", "lw": 1.1})):
            ax.plot([s["t"] for s in tl], [s["node_risk"].get(sw, 0) for s in tl], label=sw, **st)
        ev = run["events"]
        b = ev["attack_stop"]
        t = np.linspace(b, run["duration"], 100)
        r_b = max([s["node_risk"].get("s2", 0) for s in tl if abs(s["t"] - b) < 1.5] or [0.9])
        ax.plot(t, r_b * np.exp(-math.log(2) / 60 * (t - b)), "k--", lw=.8, dashes=(5, 2), label=r"théorie $R e^{-\lambda t}$")
        ax.axhline(0.8, color="k", ls=":", lw=.8)
        ax.axhline(0.2, color="0.4", ls=":", lw=.8)
        shade(ax, run)
        for d in run["decisions"]:
            if d["flow"] == "%s->%s" % (H1, SRV):
                ax.axvline(d["t"] - run["t0"], color="0.3", lw=.6)
        ax.set_ylim(0, 1.02)
        ax.set_xlabel("Temps (s)")
        ax.set_ylabel("Risque nœud $R_v$")
        ax.legend(ncol=5, fontsize=6, loc="lower center", bbox_to_anchor=(0.5, 1.0), frameon=False, handlelength=2.2)
        fig.tight_layout()
        for ext in ("png", "pdf"):
            fig.savefig(os.path.join(outdir, "fig_e4_decay.%s" % ext))
        plt.close(fig)

    # Fig. barres : débit relatif, RTT, pertes par scénario et stratégie
    by = {(a["scenario"], a["strategy"]): a for a in agg}
    scs = [s for s in ("E0", "E1", "E2", "E3", "E4") if any((s, st) in by for st in STRATS)]
    fig, axes = plt.subplots(1, 3, figsize=(7.0, 2.5))
    for ax, (key, title, scale) in zip(axes, (("tput_ratio", "Débit légitime (% réf.)", 100),
                                              ("rtt", "RTT h1 (ms)", 1),
                                              ("udp_loss", "Pertes UDP h2 (%)", 1))):
        x = np.arange(len(scs))
        for i, st in enumerate(STRATS):
            vals = [(by.get((s, st)) or {}).get(key) for s in scs]
            cis = [(by.get((s, st)) or {}).get(key + "_ci") or 0 for s in scs]
            ax.bar(x + (i - 1) * .27, [(v or 0) * scale for v in vals], .27, yerr=[c * scale for c in cis],
                   label=LABEL[st], capsize=1.5, lw=.5, error_kw={"lw": .7}, **BAR[st])
        ax.set_xticks(x)
        ax.set_xticklabels(scs)
        ax.set_title(title, fontsize=7.5)
        if key == "rtt":
            ax.set_yscale("log")
        else:
            ax.set_ylim(bottom=0)
    axes[0].legend(fontsize=6, loc="lower left", framealpha=1)
    fig.tight_layout()
    for ext in ("png", "pdf"):
        fig.savefig(os.path.join(outdir, "fig_bars.%s" % ext))
    plt.close(fig)


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--raw", default="/results/raw")
    ap.add_argument("--out", default="/results")
    ap.add_argument("--no-figures", action="store_true")
    args = ap.parse_args()
    runs = []
    for p in sorted(glob.glob(os.path.join(args.raw, "*.json"))):
        with open(p) as fh:
            runs.append(json.load(fh))
    rows = [metrics(r) for r in runs]
    agg = aggregate(rows)
    os.makedirs(args.out, exist_ok=True)
    with open(os.path.join(args.out, "runs.csv"), "w", newline="") as fh:
        keys = sorted({k for r in rows for k in r})
        w = csv.DictWriter(fh, fieldnames=keys)
        w.writeheader()
        w.writerows(rows)
    with open(os.path.join(args.out, "summary.json"), "w") as fh:
        json.dump(agg, fh, indent=1)
    latex_tables(agg, os.path.join(args.out, "tables.tex"))
    if not args.no_figures:
        figures(runs, agg, args.out)
    print("%-3s %-5s %2s %8s %8s %8s %7s %7s %7s %7s %7s" % (
        "sc", "strat", "n", "débit%", "RTTms", "UDPloss", "dispo", "détec", "réact", "R<0.2", "ctrl%"))
    for a in agg:
        def f(k, s=1.0):
            return "%.2f" % (a[k] * s) if a.get(k) is not None else "--"
        print("%-3s %-5s %2d %8s %8s %8s %7s %7s %7s %7s %7s" % (
            a["scenario"], a["strategy"], a["n"], f("tput_ratio", 100), f("rtt"), f("udp_loss"),
            f("availability", 100), f("detection_s"), f("reaction_s"), f("recovery_s"), f("overhead", 100)))


if __name__ == "__main__":
    main()
