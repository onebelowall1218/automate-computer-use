import json
import unittest
from unittest.mock import patch

from fastapi.testclient import TestClient

from app import main
from app.decision_engine import Decision
from app.observation import build_snapshot
from tests.helpers import FakeElement, make_control, make_discovery, make_window

WINDOW = make_window()


class ApiTests(unittest.TestCase):
    def setUp(self):
        self.client = TestClient(main.app)

    def assert_no_handles(self, payload):
        text = json.dumps(payload)
        for key in ("handle", "hwnd", "native_handle"):
            self.assertNotIn(key, text)

    def test_windows_endpoint_returns_opaque_ids_only(self):
        with patch.object(main, "get_open_windows", return_value=[WINDOW]):
            body = self.client.get("/windows").json()

        self.assertEqual(body["windows"][0]["window_id"], WINDOW["window_id"])
        self.assert_no_handles(body)

    def test_window_routes_return_no_native_handles(self):
        discovery = make_discovery(WINDOW, [make_control()])
        snapshot = build_snapshot([FakeElement("Bold", toggle=0)])
        with patch.object(main, "resolve_window_id", return_value=WINDOW), \
             patch.object(main, "get_window_controls", return_value=discovery), \
             patch.object(main, "observe", return_value=snapshot):
            controls = self.client.get(f"/windows/{WINDOW['window_id']}/controls")
            space = self.client.get(f"/windows/{WINDOW['window_id']}/decision-space")

        self.assertEqual(controls.status_code, 200)
        self.assertEqual(space.json()["total_choices"], 5)  # turn on, turn off, 3 system
        self.assert_no_handles(controls.json())
        self.assert_no_handles(space.json())

    def test_unknown_window_is_404(self):
        with patch.object(main, "resolve_window_id", return_value=None):
            self.assertEqual(self.client.get("/windows/win_x/controls").status_code, 404)

    def test_decide_returns_decision_without_handles(self):
        result = Decision(choice_id="system_complete", window=WINDOW, windows=[{"title": "Notepad"}],
                          choices=[{"id": "system_complete"}])
        with patch.object(main, "decide", return_value=result):
            body = self.client.post("/decide", json={"instruction": "x"}).json()

        self.assertEqual(body["decision"]["answers"]["next_action"]["choice"], "system_complete")
        self.assert_no_handles(body)

    def test_execute_maps_missing_window_to_404(self):
        with patch("app.action_executor.resolve_window_id", return_value=None):
            response = self.client.post("/execute", json={"window_id": "w", "choice_id": "c"})
        self.assertEqual(response.status_code, 404)

    def test_agent_run_returns_agent_result(self):
        with patch.object(main, "start_agent", return_value={"status": "completed", "history": []}):
            body = self.client.post("/agent/run", json={"instruction": "x"}).json()
        self.assertEqual(body["status"], "completed")

    def test_agent_run_passes_the_mode_and_rejects_unknown_ones(self):
        with patch.object(main, "start_agent", return_value={"status": "completed"}) as start:
            self.client.post("/agent/run", json={"instruction": "x", "mode": "plan"})
            self.client.post("/agent/run", json={"instruction": "x"})
        self.assertEqual([call.args[2] for call in start.call_args_list], ["plan", "decision"])
        self.assertEqual(self.client.post("/agent/run", json={"instruction": "x", "mode": "zzz"}).status_code, 422)

    def test_execute_maps_needs_approval_to_403(self):
        error = main.NeedsApprovalError('"Delete" looks risky')
        with patch.object(main, "execute_action", side_effect=error):
            response = self.client.post("/execute", json={"window_id": "w", "choice_id": "c"})
        self.assertEqual(response.status_code, 403)
        self.assertIn("looks risky", response.json()["detail"])

    def test_respond_maps_errors_and_validates_the_body(self):
        url = "/agent/runs/abc/respond"
        self.assertEqual(self.client.post(url, json={}).status_code, 422)
        self.assertEqual(self.client.post(url, json={"text": "  "}).status_code, 422)
        self.assertEqual(self.client.post(url, json={"text": "hi"}).status_code, 404)

        with patch.object(main, "resume_agent", side_effect=main.NotAwaitingHumanError("no")):
            self.assertEqual(self.client.post(url, json={"choice_id": "stop"}).status_code, 409)

    def test_respond_and_list_runs(self):
        resumed = {"run_id": "abc", "status": "completed", "history": []}
        with patch.object(main, "resume_agent", return_value=resumed) as resume:
            body = self.client.post("/agent/runs/abc/respond", json={"choice_id": "win_a"}).json()
        resume.assert_called_once_with("abc", "win_a", None, False)
        self.assertEqual(body["status"], "completed")

        with patch.object(main, "list_sessions", return_value=[{"run_id": "abc"}]):
            self.assertEqual(self.client.get("/agent/runs").json(), {"runs": [{"run_id": "abc"}]})


if __name__ == "__main__":
    unittest.main()
