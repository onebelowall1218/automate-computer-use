from io import BytesIO
import unittest
from unittest.mock import patch

from PIL import Image

from app import pointing
from app.run_journal import Run
from app.observation import build_snapshot
from tests.helpers import FakeElement

def png(size=(1200, 800), color=(10, 20, 30)):
    buffer = BytesIO()
    Image.new("RGB", size, color).save(buffer, format="PNG")
    return buffer.getvalue()


class PointingTests(unittest.TestCase):
    def test_the_smallest_control_under_a_point_is_found(self):
        snapshot = build_snapshot([FakeElement("Window", invoke=True, rect=(0, 0, 500, 500)), FakeElement("Delete", invoke=True, rect=(10, 10, 60, 40))])
        self.assertEqual(pointing.control_at(snapshot.controls, (20, 20)).name, "Delete")
        self.assertIsNone(pointing.control_at(snapshot.controls, (900, 900)))

    def test_history_keeps_the_latest_and_counts_the_earlier_steps(self):
        with patch("app.run_journal.LOG_ROOT", new=__import__("pathlib").Path(__import__("tempfile").mkdtemp())):
            run = Run("x")
            for _ in range(15):
                with run.step("wait"):
                    pass
        history = run.history(limit=12)
        self.assertEqual((history[0], len(history)), ({"earlier_steps": 3}, 13))


class ClickPointTests(unittest.TestCase):
    def click(self, name, clicks, label=None, end=None):
        from pathlib import Path
        from tempfile import mkdtemp
        from types import SimpleNamespace
        from app import agent, decision_loop
        from app.decision_engine import Decision
        actuator = SimpleNamespace(can_point=True, close=lambda: None, click_at=lambda *args: clicks.append(args), drag_at=lambda *args: clicks.append(args))
        window = {"handle": 1, "title": "Board", "window_id": "w"}
        with patch("app.run_journal.LOG_ROOT", new=Path(mkdtemp())):
            session = agent.AgentSession("x", decision_model=object(), actuator=actuator)
            patches = [patch.object(decision_loop, "observe", return_value=build_snapshot([FakeElement(name, invoke=True, rect=(0, 0, 50, 50))])),
                       patch.object(decision_loop, "window_area", return_value=(0, 0, 100, 100)),
                       patch.object(decision_loop, "capture_png", return_value=png()), patch.object(decision_loop, "capture_origin", return_value=(0, 0)),
                       patch.object(decision_loop, "POINT_SETTLE_SECONDS", 0)]
            for p in patches:
                p.start()
                self.addCleanup(p.stop)
            return session, decision_loop._click_point(session, Decision(window=window, point=(10, 10), point_end=end, target=SimpleNamespace(name=label or "", automation_id="")))

    def test_a_click_on_a_plain_spot_runs_and_a_risky_control_waits_for_approval(self):
        clicks = []
        session, done = self.click("Board", clicks)
        self.assertEqual((done, len(clicks), session.run.steps[-1].status), (True, 1, "uncertain"))  # identical screenshots: no visible change

        clicks.clear()
        session, done = self.click("Delete", clicks)
        self.assertEqual((done, clicks, session.blocked), (False, [], "system_point:10,10"))

    def test_a_drag_runs_as_one_step_from_start_to_end(self):
        moves = []
        session, done = self.click("Board", moves, end=(60, 70))
        self.assertEqual((done, moves[0][:2], session.run.steps[-1].choice_id), (True, ((10, 10), (60, 70)), "system_drag:10,10>60,70"))

    def test_a_drag_that_changed_nothing_is_tried_once_more_and_one_that_drew_is_not(self):
        from app import decision_loop
        for drew, tries in ((False, 2), (True, 1)):
            moves = []
            with patch.object(decision_loop, "changed", return_value=drew):
                session, done = self.click("Board", moves, end=(60, 70))
            self.assertEqual((len(moves), session.run.steps[-1].status), (tries, "ok" if drew else "uncertain"))

    def test_the_label_of_a_box_found_by_perception_is_checked_too(self):
        clicks = []
        session, done = self.click("Board", clicks, label="Delete account")
        self.assertEqual((done, clicks, session.blocked), (False, [], "system_point:10,10"))

if __name__ == "__main__":
    unittest.main()
