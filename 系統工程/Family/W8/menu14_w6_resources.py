"""Use reference materials from the already approved W6 mother package."""
import csv
from hashlib import sha256
from io import BytesIO, StringIO
from pathlib import Path
from zipfile import ZipFile


W6_ZIP_SHA256 = "b9b8d6eb1718b510f82e41e925f7a9145880caa8d3fe0a2dec4320ada515796e"
MOTHER_SOURCE = "W6 v16 核准母版"
VENUE_BY_SYMBOL = {"NATO": "LSEETF", "VWRA": "LSEETF", "VALU": "LSEETF"}


def load_w6_resources(path):
    raw = Path(path).read_bytes()
    if sha256(raw).hexdigest() != W6_ZIP_SHA256:
        raise ValueError("MENU14_W6_APPROVED_MOTHER_HASH_MISMATCH")
    with ZipFile(BytesIO(raw)) as archive:
        classes_csv = archive.read("data/radar_mapping.csv").decode("utf-8-sig")
        valuation_csv = archive.read("data/10_股票與股票ETF估值與部署建議.csv").decode("utf-8-sig")

    classes = {}
    for row in csv.DictReader(StringIO(classes_csv)):
        symbol, basis = row["代碼"], row["依據"]
        entry = {
            "class_id": row["分類"],
            "tenor": row["天期修正"],
            "source_reference": f"{MOTHER_SOURCE}／資產分類表。{basis}",
        }
        if "暫" in basis or "PM股性映射" in basis:
            entry["status"] = "REFERENCE"
        if symbol in VENUE_BY_SYMBOL:
            entry["market"] = VENUE_BY_SYMBOL[symbol]
        previous = classes.setdefault(symbol, entry)
        if (previous["class_id"], previous["tenor"]) != (entry["class_id"], entry["tenor"]):
            raise ValueError("MENU14_W6_CLASSIFICATION_CONFLICT")

    methods = []
    for row in csv.reader(StringIO(valuation_csv)):
        if len(row) < 8 or not (row[2] == "估值方法" or row[0] == "VALU 商品識別"):
            continue
        label, method, _, as_of, source, _, status, detail = row[:8]
        symbol = detail.removeprefix("內部代碼=") if detail.startswith("內部代碼=") else "VALU"
        methods.append({
            "ticker": symbol,
            "symbol": label,
            "method": method,
            "as_of": as_of,
            "source_reference": source,
            "status": status,
            "market": VENUE_BY_SYMBOL.get(symbol),
        })
    return {"classifications": classes, "valuation_methods": methods}
