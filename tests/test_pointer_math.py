import unittest
from unittest.mock import MagicMock

from app import motion
from app.actuators import PatternActuator, PointerActuator
from app.pointer import PointerError
from app.primitives import PRIMITIVES, Context


class MotionTests(unittest.TestCase):
    def test_ease_is_slow_at_the_ends_and_monotonic(self):
        values = [motion.ease(t / 10) for t in range(11)]
        self.assertEqual((values[0], values[-1]), (0, 1))
        self.assertLess(values[1], 0.1)
        self.assertEqual(values, sorted(values))

    def test_glide_starts_and_ends_exactly_and_bends_sideways(self):
        start, end = (0, 0), (600, 0)
        self.assertEqual(motion.path_point(start, end, 0), start)
        self.assertEqual(motion.path_point(start, end, 1), end)
        self.assertNotEqual(motion.path_point(start, end, 0.5)[1], 0)

    def test_duration_is_limited(self):
        self.assertEqual(motion.glide_seconds((0, 0), (1, 1)), motion.MIN_SECONDS)
        self.assertEqual(motion.glide_seconds((0, 0), (9000, 0)), motion.MAX_SECONDS)

    def test_click_point_is_the_visible_centre(self):
        self.assertEqual(motion.click_point((100, 100, 200, 140), (0, 0, 1000, 1000)), (150, 120))
        self.assertEqual(motion.click_point((100, 100, 200, 140), (0, 0, 150, 1000)), (125, 120))
        self.assertIsNone(motion.click_point((100, 100, 200, 140), (300, 0, 900, 900)))


class ActuatorTests(unittest.TestCase):
    def context(self):
        control = MagicMock(rectangle=(10, 10, 50, 30))
        return Context(hwnd=1, control=control, before=None, params={})

    def test_pointer_falls_back_to_the_pattern_when_the_pointer_cannot_act(self):
        fallback = MagicMock(spec=PatternActuator)
        notify = MagicMock()
        actuator = PointerActuator(overlay=MagicMock(), notify=notify, fallback=fallback)
        actuator._click = MagicMock(side_effect=PointerError("another window covers it"))
        actuator.perform(PRIMITIVES["invoke"], self.context())
        fallback.perform.assert_called_once()
        self.assertEqual(notify.call_args.args[0], "pointer_fallback")

    def test_pattern_actuator_refuses_pointer_only_primitives(self):
        with self.assertRaises(PointerError):
            PatternActuator().perform(PRIMITIVES["click"], self.context())


if __name__ == "__main__":
    unittest.main()
