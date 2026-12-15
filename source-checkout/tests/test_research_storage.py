"""Tests for signed links and isolated PostgreSQL attempt storage."""

from concurrent.futures import ThreadPoolExecutor
import os
from pathlib import Path
import sys
import unittest
import uuid

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "visualization_feedback_scripts_py"))
from sosci_context import SoSciContextError, read_sosci_context, sign_sosci_fields
from postgres_store import allocate_attempt, save_session_record


SECRET = "test-only-signing-secret-0123456789abcdef"


def signed_fields(participant="P_test", phase="SESSION1"):
    fields = {
        "participant_code": participant,
        "arm_code": "2",
        "study_phase": phase,
        "session_run_id": f"VF_{participant}_{phase}_RUN1",
        "scenario_id": "SCN03_SESSION1_v1",
    }
    return {**fields, "signature": sign_sosci_fields(fields, SECRET)}


class SignedLinkTests(unittest.TestCase):
    def test_valid_and_tampered_links(self):
        fields = signed_fields()
        self.assertEqual(read_sosci_context(fields, SECRET).group_label, "VF")
        for field in ("participant_code", "arm_code", "study_phase", "session_run_id", "scenario_id"):
            with self.subTest(field=field), self.assertRaises(SoSciContextError):
                read_sosci_context({**fields, field: fields[field] + "x"}, SECRET)
        with self.assertRaises(SoSciContextError):
            read_sosci_context({**fields, "signature": [fields["signature"], fields["signature"]]}, SECRET)
        with self.assertRaises(SoSciContextError):
            read_sosci_context({k: v for k, v in fields.items() if k != "signature"}, SECRET)
        with self.assertRaises(SoSciContextError):
            read_sosci_context(fields, "different-secret-0123456789abcdef012345")


@unittest.skipUnless(os.environ.get("TEST_DATABASE_URL"), "requires an isolated PostgreSQL database")
class PostgresTests(unittest.TestCase):
    def test_concurrent_attempts_and_immutable_messages(self):
        from unittest.mock import patch
        import psycopg

        dsn = os.environ["TEST_DATABASE_URL"]
        participant = "P_test_" + uuid.uuid4().hex
        context = read_sosci_context(signed_fields(participant), SECRET)
        with patch.dict(os.environ, {"DATABASE_URL": dsn, "POSTGRES_SSLMODE": "disable"}):
            with ThreadPoolExecutor(max_workers=8) as pool:
                attempts = list(pool.map(lambda _: allocate_attempt(context), range(8)))
            self.assertEqual(sorted(number for _, number, _ in attempts), list(range(1, 9)))
            self.assertEqual(len({run_id for run_id, _, _ in attempts}), 8)
            other_phase = read_sosci_context(signed_fields(participant, "SESSION2"), SECRET)
            self.assertEqual(allocate_attempt(other_phase)[1], 1)

            run_id = attempts[0][0]
            message = {"message_index": 1, "role": "user", "content": "test message",
                       "message_status": "complete"}
            record = {"session_id": run_id, "status": "in_progress", "messages": [message]}
            save_session_record(record)
            with self.assertRaises(ValueError):
                save_session_record({**record, "messages": [{**message, "content": "changed"}]})
            save_session_record({**record, "status": "completed", "percentage_chart": {
                "categories": {"Example": {"count": 2, "percentage": 100}}
            }})
            with self.assertRaises(ValueError):
                save_session_record(record)
            with psycopg.connect(dsn, sslmode="disable") as connection:
                status, analysis = connection.execute(
                    "SELECT status, analysis_json FROM teachcl_sessions WHERE session_run_id = %s",
                    (run_id,),
                ).fetchone()
                self.assertEqual(status, "completed")
                self.assertEqual(analysis["percentage_chart"]["categories"]["Example"]["count"], 2)


if __name__ == "__main__":
    unittest.main()
