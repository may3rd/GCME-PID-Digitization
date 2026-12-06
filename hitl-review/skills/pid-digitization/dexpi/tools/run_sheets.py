#!/usr/bin/env python3
"""run_sheets.py <job_dir> [--no-validate] [--out HTML] - one-command pipeline:
1. sheet_export.py: per-sheet DEXPI 2.0.1 XML + XSD + semantic checks + HOLD carry (writes <job>/dexpi and <job>/deliver)
2. build_combined_html.py: combined 0002A + per-sheet HTML (writes <job>/deliver/connectivity_combined_*.html)
Stops with a non-zero exit if either step fails or a sheet is not XSD-valid / not all HOLDs carried."""
import os, re, subprocess, sys
HERE = os.path.dirname(os.path.abspath(__file__))
args = sys.argv[1:]
if not args:
    sys.exit(__doc__)
job, rest = args[0], args[1:]
r = subprocess.run([sys.executable, os.path.join(HERE, "sheet_export.py"), job] + [a for a in rest if a == "--no-validate"], capture_output=True, text=True)
sys.stdout.write(r.stdout); sys.stderr.write(r.stderr)
if r.returncode:
    sys.exit("sheet_export.py failed (%d)" % r.returncode)
if "--no-validate" not in rest:
    bad = [l for l in r.stdout.splitlines() if "valid=" in l and ("valid=False" in l or not re.search(r"HOLDs carried (\d+)/\1\b", l))]
    if bad:
        sys.exit("checks failed:\n" + "\n".join(bad))
cmd = [sys.executable, os.path.join(HERE, "build_combined_html.py"), job]
if "--out" in rest:
    cmd += ["--out", rest[rest.index("--out") + 1]]
r = subprocess.run(cmd, capture_output=True, text=True)
sys.stdout.write(r.stdout); sys.stderr.write(r.stderr)
sys.exit(r.returncode)
