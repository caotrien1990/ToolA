import math
import unittest
from unittest.mock import patch

from orchestrator import web_views


class _Response:
    def __init__(self, value):
        self.value = value

    def __enter__(self):
        return self

    def __exit__(self, exc_type, exc, tb):
        return False

    def read(self):
        import json
        return json.dumps(self.value).encode("utf-8")


class ToolAHealthProbeSignalTests(unittest.TestCase):
    def make_store(self):
        store = web_views._MonitorStore.__new__(web_views._MonitorStore)
        store.opener = None
        store.allowlist = set()
        return store

    def test_get_json_records_toola_probe_elapsed_and_timestamp(self):
        store = self.make_store()
        store.opener = type("Opener", (), {"open": lambda self, url, timeout: _Response({"ready": True})})()
        with patch.object(web_views.time, "monotonic", side_effect=[10.0, 12.5]), \
             patch.object(web_views.time, "time", return_value=100.0):
            value = store.get_json("http://localhost:8083/health", measure_probe=True)
        self.assertEqual(value["_health_probe"]["elapsed_ms"], 2500.0)
        self.assertEqual(value["_health_probe"]["measured_at"], 100.0)

    def test_probe_elapsed_validation_accepts_zero_rejects_invalid_values(self):
        self.assertTrue(web_views._valid_probe_elapsed(0))
        for value in (True, "1", math.nan, math.inf, -1, None):
            self.assertFalse(web_views._valid_probe_elapsed(value))

    def test_services_binds_probe_only_to_toola_and_preserves_cached_age(self):
        store = self.make_store()
        store.toola_health = "toola"
        store.toolq_health = "toolq"
        store.health_cache = {"t": 109.0, "a": {"ready": True, "p95_ms": 9000,
            "_health_probe": {"status": "available", "elapsed_ms": 0.0, "measured_at": 90.0}},
            "q": {"status": "ok", "semantic_ready": True, "semantic_snapshot": {"rows": 1}}}
        store.schema = {"services": {"ToolA": [], "ToolQ": []}}
        with patch.object(web_views.time, "time", return_value=110.0):
            services = store.services()
        toola = services[0]
        self.assertEqual(toola["health_probe_ms"], 0.0)
        self.assertEqual(toola["health_probe_measured_at"], 90.0)
        self.assertEqual(toola["health_probe_age_s"], 20.0)
        self.assertEqual(toola["level"], "ok")
        self.assertEqual(toola["reason"], "")
        self.assertNotIn("health_probe_ms", services[1])

    def test_slow_probe_warns_but_legacy_p95_alone_does_not(self):
        self.assertEqual(web_views._level_reason("ToolA", {
            "ready": True, "queue_depth": 0, "p95_ms": 9000,
            "health_probe_ms": 2000,
        }), ("ok", ""))
        self.assertEqual(web_views._level_reason("ToolA", {
            "ready": True, "queue_depth": 0, "p95_ms": 10,
            "health_probe_ms": 2001,
        }), ("warn", "health probe >2000ms"))

    def test_probe_failure_is_unavailable_not_zero_healthy(self):
        store = self.make_store()
        store.opener = type("Opener", (), {"open": lambda self, url, timeout: (_ for _ in ()).throw(TimeoutError())})()
        value = store.get_json("http://localhost:8083/health", measure_probe=True)
        self.assertTrue(value["_down"])
        self.assertNotIn("elapsed_ms", value.get("_health_probe", {}))

    def test_malformed_json_is_unavailable_without_zero_latency(self):
        store = self.make_store()
        store.opener = type("Opener", (), {"open": lambda self, url, timeout: _Response({})})()
        with patch.object(web_views.json, "load", side_effect=ValueError("bad json")):
            value = store.get_json("http://localhost:8083/health", measure_probe=True)
        self.assertTrue(value["_down"])
        self.assertEqual(value["_health_probe"]["status"], "unavailable")
        self.assertNotIn("elapsed_ms", value["_health_probe"])

    def test_nonfinite_elapsed_is_unavailable(self):
        store = self.make_store()
        store.opener = type("Opener", (), {"open": lambda self, url, timeout: _Response({"ready": True})})()
        with patch.object(web_views.time, "monotonic", side_effect=[1.0, float("nan")]), \
             patch.object(web_views.time, "time", return_value=10.0):
            value = store.get_json("http://localhost:8083/health", measure_probe=True)
        self.assertEqual(value["_health_probe"]["status"], "unavailable")
        self.assertNotIn("elapsed_ms", value["_health_probe"])
        from pathlib import Path
        source = Path(web_views.__file__).resolve().parents[1] / "orchestrator_server.py"
        text = source.read_text(encoding="utf-8")
        self.assertIn('"p95_ms": _api_call_p95_ms()', text)
        self.assertIn('"queue_depth_semantics": "requests_in_flight"', text)
        self.assertNotIn("p95_ms >2000", web_views._level_reason.__code__.co_consts)
        self.assertEqual(web_views._level_reason("ToolA", {"ready": False, "queue_depth": 11,
            "p95_ms": 9000, "health_probe_status": "unavailable"})[0], "warn")
if __name__ == "__main__":
    unittest.main()