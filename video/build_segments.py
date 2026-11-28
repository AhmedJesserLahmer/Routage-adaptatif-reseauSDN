#!/usr/bin/env python3
"""Assemble chaque segment avec les fonctions communes en une fonction `async (page) => {...}`
exécutable par l'outil browser_run_code du serveur Playwright MCP."""
import glob, os
here = os.path.dirname(os.path.abspath(__file__))
helpers = open(os.path.join(here, "segments", "_helpers.js")).read()
os.makedirs(os.path.join(here, "work"), exist_ok=True)
for f in sorted(glob.glob(os.path.join(here, "segments", "0*.js"))):
    body = open(f).read()
    out = os.path.join(here, "work", os.path.basename(f))
    with open(out, "w") as fh:
        fh.write("async (page) => {\n" + helpers + "\n" + body + "\n}\n")
    print(out)
