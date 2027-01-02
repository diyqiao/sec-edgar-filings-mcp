from __future__ import annotations

import gzip
import json
import sys
import threading
import unittest
import urllib.request
from http.server import ThreadingHTTPServer
from pathlib import Path
from unittest.mock import patch

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from src import engine, main as actor_main


class TestSecEdgarFilingsMcp(unittest.TestCase):
    def setUp(self) -> None:
        engine._TICKER_CACHE["ts"] = 0.0
        engine._TICKER_CACHE["rows"] = []

    def test_decode_gzip_body(self) -> None:
        payload = b'{"ok":true}'
        gz = gzip.compress(payload)
        self.assertEqual(engine._decode_body(gz, "gzip"), payload)
        self.assertEqual(engine._decode_body(gz, ""), payload)

    def test_search_sec_company_ranking(self) -> None:
        fake_dir = {
            "0": {"cik_str": 320193, "ticker": "AAPL", "title": "Apple Inc."},
            "1": {"cik_str": 1652044, "ticker": "GOOGL", "title": "Alphabet Inc."},
            "2": {"cik_str": 12345, "ticker": "AAPLC", "title": "Apple Corp Demo"},
        }
        with patch.object(engine, "_http_json", return_value=fake_dir):
            res = engine.search_sec_company(query="aapl", max_results=5)
        self.assertEqual(res["matched_count"], 2)
        self.assertEqual(res["matches"][0]["ticker"], "AAPL")
        self.assertEqual(res["matches"][0]["cik"], "0000320193")

    def test_search_sec_company_by_cik(self) -> None:
        fake_dir = {"0": {"cik_str": 320193, "ticker": "AAPL", "title": "Apple Inc."}}
        with patch.object(engine, "_http_json", return_value=fake_dir):
            res = engine.search_sec_company(query="320193")
        self.assertEqual(res["matches"][0]["ticker"], "AAPL")

    def test_get_sec_filings_filters_and_archive_url(self) -> None:
        fake_dir = {"0": {"cik_str": 320193, "ticker": "AAPL", "title": "Apple Inc."}}
        fake_sub = {
            "name": "Apple Inc.",
            "sic": "3571",
            "sicDescription": "Electronic Computers",
            "tickers": ["AAPL"],
            "exchanges": ["Nasdaq"],
            "fiscalYearEnd": "0926",
            "filings": {
                "recent": {
                    "form": ["10-K", "4", "8-K"],
                    "accessionNumber": ["0000320193-26-000100", "0000320193-26-000101", "0000320193-26-000102"],
                    "filingDate": ["2026-11-01", "2026-10-20", "2026-10-15"],
                    "reportDate": ["2026-09-26", "", "2026-10-15"],
                    "acceptanceDateTime": ["2026-11-01T21:00:00Z", "", "2026-10-15T12:00:00Z"],
                    "primaryDocument": ["aapl-20260926.htm", "doc4.xml", "aapl-8k.htm"],
                    "primaryDocDescription": ["10-K", "4", "8-K"],
                    "items": [[], [], ["2.02", "9.01"]],
                }
            },
        }
        with patch.object(engine, "_http_json", side_effect=[fake_dir, fake_sub]):
            res = engine.get_sec_filings(ticker_or_cik="AAPL", forms=["10-K", "8-K"], max_results=10)
        self.assertEqual(res["returned_count"], 2)
        self.assertEqual(
            res["filings"][0]["filing_url"],
            "https://www.sec.gov/Archives/edgar/data/320193/000032019326000100/aapl-20260926.htm",
        )
        self.assertEqual(res["filings"][1]["items"], ["2.02", "9.01"])

    def test_get_company_xbrl_metrics_prefers_latest_tag_and_ratios(self) -> None:
        fake_facts = {
            "entityName": "Apple Inc.",
            "facts": {
                "us-gaap": {
                    "Revenues": {
                        "units": {"USD": [{"val": 62900, "start": "2017-10-01", "end": "2018-09-29", "fy": 2018, "fp": "FY", "form": "10-K", "filed": "2018-11-05"}]}
                    },
                    "RevenueFromContractWithCustomerExcludingAssessedTax": {
                        "units": {
                            "USD": [
                                {"val": 400000, "start": "2024-09-29", "end": "2025-09-27", "fy": 2025, "fp": "FY", "form": "10-K", "filed": "2025-11-01"},
                                {"val": 440000, "start": "2025-09-28", "end": "2026-09-26", "fy": 2026, "fp": "FY", "form": "10-K", "filed": "2026-11-01"},
                                {"val": 100000, "start": "2026-06-28", "end": "2026-09-26", "fy": 2026, "fp": "Q4", "form": "10-K", "filed": "2026-11-01"},
                            ]
                        }
                    },
                    "NetIncomeLoss": {
                        "units": {
                            "USD": [
                                {"val": 100000, "start": "2024-09-29", "end": "2025-09-27", "fy": 2025, "fp": "FY", "form": "10-K", "filed": "2025-11-01"},
                                {"val": 110000, "start": "2025-09-28", "end": "2026-09-26", "fy": 2026, "fp": "FY", "form": "10-K", "filed": "2026-11-01"},
                            ]
                        }
                    },
                    "StockholdersEquity": {
                        "units": {"USD": [{"val": 220000, "end": "2026-09-26", "fy": 2026, "fp": "FY", "form": "10-K", "filed": "2026-11-01"}]}
                    },
                }
            },
        }
        with patch.object(engine, "_http_json", return_value=fake_facts):
            res = engine.get_company_xbrl_metrics(ticker_or_cik="0000320193", metrics=["revenue", "net_income", "stockholders_equity"], period="annual")
        self.assertEqual(res["metrics"]["revenue"]["latest"]["val"], 440000)
        self.assertEqual(res["metrics"]["revenue"]["latest"]["tag"], "RevenueFromContractWithCustomerExcludingAssessedTax")
        self.assertAlmostEqual(res["metrics"]["revenue"]["yoy_pct"], 10.0, places=2)
        self.assertAlmostEqual(res["ratios"]["net_margin_pct"], 25.0, places=2)
        self.assertAlmostEqual(res["ratios"]["roe_pct"], 50.0, places=2)

    def test_mcp_http_server_and_guards(self) -> None:
        srv = ThreadingHTTPServer(("127.0.0.1", 0), actor_main.make_handler())
        port = srv.server_address[1]
        th = threading.Thread(target=srv.serve_forever, daemon=True)
        th.start()
        try:
            health = json.loads(urllib.request.urlopen(f"http://127.0.0.1:{port}/health", timeout=5).read().decode())
            self.assertTrue(health["ok"])
            self.assertEqual(len(health["tools"]), 3)
            req = urllib.request.Request(
                f"http://127.0.0.1:{port}/mcp",
                data=json.dumps({"jsonrpc": "2.0", "id": 1, "method": "tools/list", "params": {}}).encode("utf-8"),
                headers={"Content-Type": "application/json"},
                method="POST",
            )
            tools = json.loads(urllib.request.urlopen(req, timeout=5).read().decode())
            self.assertEqual(len(tools["result"]["tools"]), 3)
            bad = urllib.request.Request(
                f"http://127.0.0.1:{port}/mcp",
                data=json.dumps({"jsonrpc": "2.0", "id": 2, "method": "tools/call", "params": {"name": "no_such_tool", "arguments": {}}}).encode("utf-8"),
                headers={"Content-Type": "application/json"},
                method="POST",
            )
            err = json.loads(urllib.request.urlopen(bad, timeout=5).read().decode())
            self.assertTrue(err["result"]["isError"])
        finally:
            srv.shutdown()
            srv.server_close()
        with self.assertRaises(ValueError):
            engine._resolve_proxy("http://127.0.0.1:7907")
        with self.assertRaises(ValueError):
            engine._pad_cik("abc")


class TestDirectoryHandshake(unittest.TestCase):
    def test_public_metadata_without_charging(self):
        with patch.object(actor_main, "_charge_ppe_event") as charge:
            for requested, expected in (("2024-11-05", "2024-11-05"),
                                        ("2025-03-26", "2025-03-26"),
                                        ("2025-06-18", "2025-06-18"),
                                        ("2025-11-25", "2025-11-25"),
                                        ("unknown", "2025-11-25")):
                reply = actor_main.handle_jsonrpc({
                    "jsonrpc": "2.0", "id": 0, "method": "initialize",
                    "params": {"protocolVersion": requested},
                })
                self.assertEqual(reply["result"]["protocolVersion"], expected)
                self.assertEqual(reply["id"], 0)
            self.assertEqual(actor_main.handle_jsonrpc(
                {"jsonrpc": "2.0", "id": 1, "method": "ping"}
            )["result"], {})
            charge.assert_not_called()

    def test_http_notification_and_get(self):
        from http.client import HTTPConnection

        with ThreadingHTTPServer(("127.0.0.1", 0), actor_main.make_handler()) as server:
            worker = threading.Thread(target=server.serve_forever,
                                      kwargs={"poll_interval": 0.05}, daemon=True)
            worker.start()
            try:
                conn = HTTPConnection(*server.server_address, timeout=3)
                self.addCleanup(conn.close)
                conn.request("POST", "/mcp", json.dumps({
                    "jsonrpc": "2.0", "method": "notifications/initialized"
                }), {"Content-Type": "application/json"})
                result = conn.getresponse()
                self.assertEqual((result.status, result.read()), (202, b""))
                conn.request("GET", "/mcp", headers={"Accept": "text/event-stream"})
                result = conn.getresponse()
                self.assertEqual(result.status, 405)
                self.assertEqual(result.getheader("Allow"), "POST")
                result.read()
            finally:
                server.shutdown()
                worker.join(timeout=2)


if __name__ == "__main__":
    unittest.main()
