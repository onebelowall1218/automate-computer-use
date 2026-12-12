from types import SimpleNamespace
import unittest
from unittest.mock import patch

from app.console.api import ConsoleApi


def response(body, ok=True):
    return SimpleNamespace(ok=ok, text="", json=lambda: body, raise_for_status=lambda: None)


class ConsoleApiTests(unittest.TestCase):
    def setUp(self):
        self.api = ConsoleApi("http://host:1/")

    def test_start_and_respond_post_to_agent_endpoints(self):
        with patch("app.console.api.requests.post", return_value=response({"status": "completed"})) as post:
            self.api.start("do it")
            self.api.respond("abc", choice_id="stop")

        self.assertEqual(post.call_args_list[0].args[0], "http://host:1/agent/run")
        self.assertEqual(post.call_args_list[1].args[0], "http://host:1/agent/runs/abc/respond")
        self.assertEqual(post.call_args_list[1].kwargs["json"], {"choice_id": "stop", "text": None, "background": True})

    def test_server_errors_surface_their_detail(self):
        with patch("app.console.api.requests.post", return_value=response({"detail": "nope"}, ok=False)):
            with self.assertRaisesRegex(RuntimeError, "nope"):
                self.api.start("x")

    def test_pending_returns_only_runs_awaiting_a_human(self):
        runs = {"runs": [{"status": "completed"}, {"status": "awaiting_human"}]}
        with patch("app.console.api.requests.get", return_value=response(runs)):
            self.assertEqual(self.api.pending(), [{"status": "awaiting_human"}])


if __name__ == "__main__":
    unittest.main()
