import json
import sys
from xml.etree import ElementTree

root = ElementTree.parse(sys.argv[1]).getroot()
for node in root.iter("node"):
    if node.get("package") != "test.offline.pinned02":
        continue
    for attr in ("text", "content-desc"):
        text = node.get(attr, "")
        start = text.find('{"position"')
        if start < 0:
            continue
        result, _ = json.JSONDecoder().raw_decode(text[start:])
        assert result["position"]["quantity_decimal"] == "12.750"
        assert result["instrument"]["ticker"] == "SYNTH-02"
        assert result["before"] == result["after"]
        assert result["trade_authorization"] == "NONE"
        print(json.dumps(result, indent=2))
        sys.exit(0)
sys.exit(1)
