"""Build this household's Menu 10 entry from its verified Project source."""
import argparse
from hashlib import sha256
from pathlib import Path

ORIGINAL = {
    "arthur_menu_entry.py": "9cc2c8d14f468b9f6c7bfc162028b18d8e5ec89e002177f80eff030b5414c727",
    "joseph_menu_entry.py": "5e5789f48cabbd49d9cd7b715b856986cc5cf9a554b55297a518a13a1e79f425",
    "mou_menu_entry.py": "87015115fe94925efdd5f2fa29e0399370112ed4533e9c42c3c604b9e4bfbe5d",
    "lilian_menu_entry.py": "2cdaa68099e2c2122e73af5dc504e9103d1ae83cebdb460adfd4774268ec14fd",
}
CHANGES = {
    "更新生活狀況與投資需求": "人生階段更新",
    "請告訴我這次有哪一項生活狀況或投資需求需要更新。": "你現在進入了哪個人生階段？",
}


def build(source, destination):
    data = source.read_bytes()
    if sha256(data).hexdigest() != ORIGINAL.get(source.name):
        raise ValueError("本人入口與正式來源指紋不同")
    for old, new in CHANGES.items():
        if data.count(old.encode()) != 1:
            raise ValueError(f"無法確認原句位置：{old}")
        data = data.replace(old.encode(), new.encode())
    compile(data, source.name, "exec")
    target = destination / source.name
    destination.mkdir(parents=True, exist_ok=True)
    if target.exists():
        if target.read_bytes() != data:
            raise FileExistsError(target)
    else:
        with target.open("xb") as output:
            output.write(data)
    return sha256(target.read_bytes()).hexdigest()


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("source", type=Path)
    parser.add_argument("destination", type=Path)
    args = parser.parse_args()
    print(build(args.source, args.destination))
