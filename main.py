"""Start HITL-Review from the repo root: python -X utf8 main.py [jobs_root] [port]"""
import os, runpy

runpy.run_path(os.path.join(os.path.dirname(os.path.abspath(__file__)), "hitl-review", "server", "app.py"), run_name="__main__")
