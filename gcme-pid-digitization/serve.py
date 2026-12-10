"""Start GCME-PID-Digitization (kept so existing shortcuts work): python -X utf8 gcme-pid-digitization/serve.py [jobs_root] [port]"""
import os, runpy, sys

runpy.run_path(os.path.join(os.path.dirname(os.path.abspath(__file__)), "server", "app.py"), run_name="__main__")
