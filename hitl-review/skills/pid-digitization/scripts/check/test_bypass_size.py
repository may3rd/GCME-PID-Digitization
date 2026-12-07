"""Self-check for R25 bypass_size() in clean_and_finalize.py."""
import sys
from pathlib import Path
sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from clean_and_finalize import bypass_size, printed_size

assert bypass_size('4"', ['4"']) == ('4"', "INFERRED", 'R25: main=4" = bypass valve=4"', ['4"'])
assert bypass_size('4"', ['4"'], '4"')[:2] == ('4"', "OK")
assert bypass_size('6"', ['4"'])[:2] == ("", "HOLD") and bypass_size('6"', ['4"'])[3] == ['6"', '4"']
assert bypass_size('4"', ['4"'], '3"')[:2] == ("", "HOLD")
assert bypass_size('4"', [])[:2] == ("", "HOLD")
assert bypass_size('4"', ['4"'], reducer=True)[:2] == ("", "HOLD")
assert bypass_size('1½"', [], '¾"')[:2] == ("", "HOLD")          # note disagrees with main, no valve size
assert bypass_size("", [], '¾"')[:2] == ('¾"', "OK")             # printed note alone
assert printed_size({"attributes": {"printed_text": '¾"P'}}) == '¾"'
assert printed_size({"attributes": {"position_text": "LO"}}) == ""
assert printed_size({"attributes": {"size_as_drawn": '1 1/2"'}}) == '1 1/2"'
print("bypass size ok")
