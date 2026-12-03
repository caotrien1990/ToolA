# F-C31: dispatcher S4 schema rejects must leave ONE minimal event row
# (sessions.db via the durable sink) instead of returning before any persist.
from __future__ import annotations

import tempfile
import unittest
from pathlib import Path
from unittest import mock

import code_tools
import orchestrator_server as srv
from orchestrator.server.audit_writer import DurableAuditWriter


class Fc31SchemaRejectPersistenceTests(unittest.TestCase):
    def setUp(self) -> None:
        self._temp_dir = tempfile.TemporaryDirectory()
        self.root = Path(self._temp_dir.name)
        self.project = self.root / "project"
        self.project.mkdir()
        self.committed = []
        writer = DurableAuditWriter(
            self.root / "fc31.db",
            srv._persist_durable_session_event,
            auto_start=False,
            poll_interval_s=0.01,
        )
        old_writer = srv._DURABLE_AUDIT
        srv._DURABLE_AUDIT = writer
        self.addCleanup(setattr, srv, "_DURABLE_AUDIT", old_writer)
        self.addCleanup(lambda: writer.shutdown(timeout=2.0, drain=False))
        self.writer = writer

        def fake_log_session_event(*args, **kwargs):
            self.committed.append((args, kwargs))
            return len(self.committed)

        patcher = mock.patch.object(code_tools, "_log_session_event", side_effect=fake_log_session_event)
        patcher.start()
        self.addCleanup(patcher.stop)

    def tearDown(self) -> None:
        self.doCleanups()
        self._temp_dir.cleanup()

    def _drain(self):
        self.writer.start()
        self.assertTrue(self.writer.wait_until_idle(3.0))
    def test_unsupported_field_reject_persists_error_row(self):
        srv._fc31_persist_schema_reject(
            "search_code",
            {"project_path": str(self.project), "bogus_param": 1},
            "UNSUPPORTED_FIELD",
            "Unsupported field(s) for search_code: bogus_param",
            "agent-fc31",
        )
        self._drain()
        self.assertEqual(len(self.committed), 1)
        args, kwargs = self.committed[0]
        self.assertEqual(args[1], "search_code")
        self.assertEqual(args[5], "error")
        self.assertEqual(args[3].get("error_name"), "UNSUPPORTED_FIELD")
        self.assertTrue(args[3].get("schema_reject"))
        self.assertIn("bogus_param", args[6])

    def test_missing_required_reject_persists_error_row(self):
        srv._fc31_persist_schema_reject(
            "read_file_range",
            {"project_path": str(self.project)},
            "MISSING_REQUIRED_FIELD",
            "missing required field(s): file_path",
            "agent-fc31",
        )
        self._drain()
        self.assertEqual(len(self.committed), 1)
        args, _ = self.committed[0]
        self.assertEqual(args[3].get("error_name"), "MISSING_REQUIRED_FIELD")

    def test_persistence_failure_never_raises(self):
        with mock.patch.object(srv, "_stage_durable_session_event", side_effect=RuntimeError("sink down")):
            srv._fc31_persist_schema_reject(
                "search_code", {}, "UNSUPPORTED_FIELD", "msg", "",
            )
        self.assertEqual(self.committed, [])

    def test_dispatcher_s4_sites_call_the_persist_helper(self):
        import inspect
        src = inspect.getsource(srv._dispatch_tool_call_request)
        self.assertGreaterEqual(src.count("_fc31_persist_schema_reject("), 5)


if __name__ == "__main__":
    unittest.main()
