"""Exercise the study flow with a fake model and an isolated PostgreSQL database."""

import os
from pathlib import Path
import sys
import unittest
from unittest.mock import patch
import uuid

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "visualization_feedback_scripts_py"))
from sosci_context import sign_sosci_fields


@unittest.skipUnless(os.environ.get("TEST_DATABASE_URL"), "requires an isolated PostgreSQL database")
class StreamlitFlowTests(unittest.TestCase):
    def test_signed_conversation_and_reflection(self):
        from streamlit.testing.v1 import AppTest
        import psycopg

        secret = "test-only-signing-secret-0123456789abcdef"
        participant = "P_ui_" + uuid.uuid4().hex
        fields = {
            "participant_code": participant,
            "arm_code": "2",
            "study_phase": "SESSION1",
            "session_run_id": f"VF_{participant}_SESSION1_RUN1",
            "scenario_id": "SCN03_SESSION1_v1",
        }
        fields["signature"] = sign_sosci_fields(fields, secret)
        settings = {
            "DATABASE_URL": os.environ["TEST_DATABASE_URL"],
            "POSTGRES_SSLMODE": "disable",
            "OPENAI_API_KEY": "test-only-no-api-calls",
            "TEACHCL_SOSCI_HMAC_SECRET": secret,
            "TEACHCL_REQUIRE_SOSCI": "true",
        }
        coding = {"turns": [{"turn": 1, "codes": ["A1", "B2"]}]}
        pattern = {"pattern": "balanced_codesign", "pattern_label": "Balanced", "confidence": 0.8}
        feedback = {"feedback": "Test reflection", "validation": {"is_valid": True, "errors": []}}
        app_path = Path(__file__).resolve().parents[1] / "visualization_feedback_scripts_py" / "app.py"
        with patch.dict(os.environ, settings), \
             patch("llm_client.stream_openai", return_value=iter(["Test reply"])), \
             patch("interaction_tracker.code_interaction", return_value=coding), \
             patch("pattern_detector.detect_interaction_pattern", return_value=pattern), \
             patch("feedback_generator.generate_feedback", return_value=feedback):
            app = AppTest.from_file(str(app_path), default_timeout=30)
            app.query_params.update(fields)
            app.run()
            self.assertFalse(app.exception, str(app.exception))
            app.chat_input[0].set_value("Test teacher message").run()
            self.assertFalse(app.exception, str(app.exception))
            next(button for button in app.button if button.label.startswith("Finish collaboration")).click().run()
            self.assertFalse(app.exception, str(app.exception))
            self.assertTrue(app.session_state["collaboration_completed"])
            second = AppTest.from_file(str(app_path), default_timeout=30)
            second.query_params.update(fields)
            second.run()
            self.assertFalse(second.exception, str(second.exception))
            self.assertEqual(second.session_state["attempt_number"], 2)

        with psycopg.connect(settings["DATABASE_URL"], sslmode="disable") as connection:
            rows = connection.execute(
                "SELECT status, analysis_json FROM teachcl_sessions WHERE participant_code = %s ORDER BY attempt_number",
                (participant,),
            ).fetchall()
            self.assertEqual([row[0] for row in rows], ["completed", "in_progress"])
            self.assertEqual(rows[0][1]["percentage_chart"]["categories"]["Task Setup (Neutral)"]["count"], 1)
            self.assertEqual(rows[0][1]["percentage_chart"]["categories"]["Task Setup (Neutral)"]["percentage"], 50)


if __name__ == "__main__":
    unittest.main()
