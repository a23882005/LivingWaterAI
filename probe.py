import hashlib
import json
import sqlite3
from contextlib import closing
from pathlib import Path

from family_conversation_lease import VerifiedWork
from family_menu02 import FAMILY_NAMES, HOUSEHOLD_NAMES, TABLES, read_menu02

path = Path("/tmp/synthetic.sqlite")
client = "fam_" + "0" * 31 + "1"
position = dict(client_id=client, account_key="fixture-account", instrument_key="fixture-asset",
                as_of_utc="2026-01-01T00:00:00Z", quantity_decimal="12.750")
instrument = dict(client_id=client, instrument_key="fixture-asset", ticker="SYNTH-02")
with closing(sqlite3.connect(path)) as db:
    db.execute("CREATE TABLE family_member_identity(client_id, family_alias)")
    db.execute("INSERT INTO family_member_identity VALUES (?,?)", (client, FAMILY_NAMES["AR"]))
    for table in TABLES:
        row = {"portfolio_position": position, "portfolio_instrument": instrument}.get(table)
        columns = list(row) if row else ["client_id"]
        db.execute(f"CREATE TABLE {table} ({','.join(columns)})")
        if row:
            db.execute(f"INSERT INTO {table} VALUES ({','.join('?' for _ in columns)})", tuple(row.values()))
    db.commit()

before = hashlib.sha256(path.read_bytes()).hexdigest()
result = read_menu02(account="AR", client_id=client, official_file_id="fixture",
                     downloaded_file_id="fixture", db_path=path, drive_sha256=before,
                     verified_work=VerifiedWork(HOUSEHOLD_NAMES["AR"], 2))
tables = result["snapshot"]["tables"]
after = hashlib.sha256(path.read_bytes()).hexdigest()
assert result["status"] == "OK" and result["trade_authorization"] == "NONE"
assert tables["portfolio_position"] == [position]
assert tables["portfolio_instrument"] == [instrument]
assert before == after == result["source_sha256"]
assert not any(path.with_name(path.name + suffix).exists() for suffix in ("-journal", "-wal", "-shm"))
print(json.dumps(dict(position=tables["portfolio_position"][0], instrument=tables["portfolio_instrument"][0],
                      before=before, after=after, trade_authorization=result["trade_authorization"])))
