"""Verify 0050 prices for both Taiwan Stock Exchange identifiers."""

import argparse
import csv
from datetime import date, timedelta
import json
from pathlib import Path
from shutil import copytree
import sys
from tempfile import TemporaryDirectory


def verify(runtime):
    with TemporaryDirectory(prefix="menu04-market-alias-") as folder:
        repo = Path(folder)
        copytree(runtime / "系統工程", repo / "系統工程")
        sys.path.insert(0, str(repo / "系統工程/Family/W8"))
        from on_demand_market_observations import build_member_market_observations

        cache = repo / "data/market_history/global"
        cache.mkdir(parents=True)
        days = [(date(2026, 11, 18) + timedelta(days=i)).isoformat() for i in range(22)]
        with (cache / "0050.TW.csv").open("w", newline="") as handle:
            csv.writer(handle).writerows(
                [("Date", "Open", "High", "Low", "Close", "Volume")]
                + [(day, 100, 102, 99, 101, 1000) for day in days]
            )
        (cache / "manifest.json").write_text(json.dumps({"items": {"0050.TW": {
            "status": "OK", "rows": len(days), "latest_observation": days[-1],
            "last_verified_utc": "2026-12-10T00:00:00Z",
        }}}))

        def read_price(exchange, currency="TWD", isin="TW0000050004"):
            listing = dict(instrument_key="test-0050", ticker="0050",
                           exchange_code=exchange, quote_currency=currency,
                           isin=isin, identity_state="KNOWN", instrument_type="ETF")
            snapshot = {"client_id": "synthetic", "source_sha256": "0" * 64, "tables": {
                "portfolio_instrument": [listing],
                "portfolio_position": [{"instrument_key": "test-0050"}],
            }}
            return build_member_market_observations(
                snapshot, [], None, repo_root=repo, equity_symbol="0050",
                evaluation_at="2026-12-10T12:00:00Z",
            )

        for exchange in ("XTAI", "TWSE"):
            outcome = read_price(exchange)
            assert not outcome["missing"], (exchange, outcome["missing"])
            asset, = outcome["assets"]
            assert (asset["provider_symbol"], asset["observed_close"]) == ("0050.TW", 101)
            assert asset["analysis_identity_mapping"]["held_exchange"] == exchange
            assert outcome["formal_deployment_eligible"] is False
            print(exchange, asset["provider_symbol"], asset["observed_close"])

        for exchange, currency, isin, expected in (
            ("TPEX", "TWD", "TW0000050004", "EXCHANGE"),
            ("TWSE", "USD", "TW0000050004", "IDENTITY"),
            ("TWSE", "TWD", "TW0000056001", "IDENTITY"),
        ):
            outcome = read_price(exchange, currency, isin)
            assert not outcome["assets"], (exchange, currency, isin)
            missing, = outcome["missing"]
            assert missing["code"] == f"ANALYSIS_MARKET_ALIAS_{expected}_MISMATCH", missing
            print(exchange, currency, isin, missing["code"])


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("runtime", type=Path)
    verify(parser.parse_args().runtime.resolve())
