"""Self-check for the build_pipes.py fraction guard filter (whitelist of slash fractions printed in line-number labels)."""
import re
FR = re.compile(r'(?<![\d/])(\d-)?\d/\d+"')
PRINTED = {f.group(0) for t in ['3/4"-PL-21-009006-B2A1-H', '1½"-PL-21-009016-B4A1-H'] for f in FR.finditer(t)}
flag = lambda v: any(f.group(0) not in PRINTED for f in FR.finditer(v))
assert not flag('3/4"-PL-21-009006-B2A1-H') and not flag('3/4" | 3/4"')
assert flag('1-1/2"') and flag('1/2"') and not flag('1½"') and not flag('¾"')
print("fraction guard ok")
