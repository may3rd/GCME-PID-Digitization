"""Self-check for R25 bypass_size() in clean_and_finalize.py."""
import sys
from pathlib import Path
sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from clean_and_finalize import bypass_size, printed_size

assert bypass_size('4"', ['4"']) == ('4"', "OK", 'R25: bypass valve size 4" wins', ['4"'])
assert bypass_size('4"', ['4"'], '4"')[:2] == ('4"', "OK")
assert bypass_size('6"', ['4"'])[:2] == ('4"', "OK") and bypass_size('6"', ['4"'])[3] == ['6"', '4"']  # valve wins over main
assert bypass_size('4"', ['4"'], '3"')[:2] == ('4"', "OK")          # valve wins over note
assert bypass_size('4"', ['4"', '3"'])[:2] == ("", "HOLD")           # valves disagree
assert bypass_size('4"', [])[:2] == ("", "HOLD")
assert bypass_size('4"', ['4"'], reducer=True)[:2] == ("", "HOLD")
assert bypass_size('1½"', [], '¾"')[:2] == ('¾"', "OK")          # no valve size: printed note sets it, main never does
assert bypass_size("", [], '¾"')[:2] == ('¾"', "OK")             # printed note alone
assert printed_size({"attributes": {"printed_text": '¾"P'}}) == '¾"'
assert printed_size({"attributes": {"position_text": "LO"}}) == ""
assert printed_size({"attributes": {"size_as_drawn": '1 1/2"'}}) == '1 1/2"'
print("bypass size ok")
