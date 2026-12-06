import sys
from lxml import etree
xsd = etree.XMLSchema(etree.parse(sys.argv[1]))
for f in sys.argv[2:]:
    doc = etree.parse(f)
    ok = xsd.validate(doc)
    print(f"{f}: root=<{doc.getroot().tag}> valid={ok}")
    for e in list(xsd.error_log)[:5]:
        print("   ", e.line, e.message[:200])
