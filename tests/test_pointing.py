import base64
from io import BytesIO
import unittest
from unittest.mock import patch

from PIL import Image

from app import pointing
from app.run_journal import Run
from app.observation import build_snapshot
from tests.helpers import FakeElement

RECT = (100, 50, 1000, 650)


def png(size=(1200, 800), color=(10, 20, 30)):
    buffer = BytesIO()
    Image.new("RGB", size, color).save(buffer, format="PNG")
    return buffer.getvalue()


class PointingTests(unittest.TestCase):
    def test_cells_tile_the_area_exactly_and_are_labelled_from_the_top_left(self):
        cells = pointing.grid_cells(RECT, 6, 4)
        self.assertEqual(len(cells), 24)
        self.assertEqual((cells["A1"][0], cells["A1"][1], cells["F4"][2], cells["F4"][3]), RECT)
        self.assertEqual(cells["B1"][0], cells["A1"][2])
        self.assertEqual(cells["A2"][1], cells["A1"][3])

    def test_zoom_goes_cell_by_cell_and_stops_once_the_cell_is_small(self):
        asked = []

        def ask(image, kind, state, instructions, criteria):
            asked.append(state["zoom_level"])
            return "C2", 0.9

        x, y = pointing.choose_point(ask, png(), RECT, "x", [], origin=(0, 0))
        first = pointing.grid_cells(RECT, 6, 4)["C2"]
        second = pointing.grid_cells(first, 4, 4)["C2"]
        self.assertEqual(asked, [1, 2])  # the second cell is already under the size limit
        self.assertEqual((x, y), pointing.centre(second))

    def test_point_here_stops_at_the_centre_and_cancel_returns_none(self):
        self.assertEqual(pointing.choose_point(lambda *a: (pointing.POINT_HERE, 1), png(), RECT, "x", [], origin=(0, 0)), pointing.centre(RECT))
        self.assertIsNone(pointing.choose_point(lambda *a: (pointing.POINT_CANCEL, 1), png(), RECT, "x", [], origin=(0, 0)))

    def test_grid_image_is_a_png_of_the_cropped_area(self):
        cells = pointing.grid_cells(RECT, 3, 3)
        image = Image.open(BytesIO(base64.b64decode(pointing.draw_grid(png(), RECT, cells))))
        self.assertEqual(image.width / image.height, 900 / 600)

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
    def click(self, name, clicks):
        from pathlib import Path
        from tempfile import mkdtemp
        from types import SimpleNamespace
        from app import agent, decision_loop
        from app.decision_engine import Decision
        actuator = SimpleNamespace(can_point=True, close=lambda: None, click_at=lambda *args: clicks.append(args))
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
            return session, decision_loop._click_point(session, Decision(window=window, point=(10, 10)))

    def test_a_click_on_a_plain_spot_runs_and_a_risky_control_waits_for_approval(self):
        clicks = []
        session, done = self.click("Board", clicks)
        self.assertEqual((done, len(clicks), session.run.steps[-1].status), (True, 1, "uncertain"))  # identical screenshots: no visible change

        clicks.clear()
        session, done = self.click("Delete", clicks)
        self.assertEqual((done, clicks, session.blocked), (False, [], "system_point:10,10"))


if __name__ == "__main__":
    unittest.main()
