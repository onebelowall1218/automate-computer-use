from io import BytesIO
from tempfile import TemporaryDirectory
import unittest

from PIL import Image

from app.models.errors import ModelError
from app.models.llm.base import Reply
from app.perception import Element, Perception, Scene
from app.perception.detectors.ocr import _phrases
from app.perception.detectors.yolo import tile_origins
from app.perception.fusion import fuse
from app.perception.vlm import Located, parse_located
from app.run_journal import Run


def box(kind, bbox, conf=0.9, label=""):
    return Element(kind, label, bbox, conf, "yolo")


def png(size=(1920, 1080)):
    buffer = BytesIO()
    Image.new("RGB", size, (30, 30, 30)).save(buffer, format="PNG")
    return buffer.getvalue()


class FakeAsk:
    """Stands in for the app's recorded decision call: answers one choice and remembers what it was shown."""

    def __init__(self, choice):
        self.choice, self.asked = choice, []

    def __call__(self, images, kind, state, instructions, criteria):
        self.asked.append((images, criteria))
        return self.choice, 0.9


class FakeLlm:
    """Stands in for an LlmHandler: the vision call goes through `provider.complete`."""

    def __init__(self, located=None, error=None):
        self.located, self.error, self.calls = located, error, 0
        self.provider = self

    def complete(self, messages, schema, images=()):
        self.calls += 1
        if self.error:
            raise self.error
        return Reply(self.located.model_dump_json())


def scene_with(elements, origin=(0, 0)):
    scene = Scene([], (1920, 1080), origin, png())
    for element in elements:
        scene.add(element)
    return scene


class TilingTests(unittest.TestCase):
    def test_tiles_cover_the_image_and_the_last_one_is_pulled_inward(self):
        starts = tile_origins(1920, 640, 0.2)
        self.assertEqual(starts, [0, 512, 1024, 1280])
        self.assertEqual(starts[-1] + 640, 1920)
        self.assertEqual(tile_origins(500, 640, 0.2), [0])


class FusionTests(unittest.TestCase):
    def test_text_labels_the_smallest_box_around_it_and_unclaimed_text_stays(self):
        outer, inner = box("Navigation", (0, 0, 400, 100)), box("Button", (10, 10, 110, 50))
        claimed, loose = Element("text", "Sign In", (20, 20, 100, 40), 0.9, "ocr"), Element("text", "Footer", (500, 900, 560, 920), 0.9, "ocr")
        fused = fuse([outer, inner], [claimed, loose], (1920, 1080))
        by_label = {e.label: e for e in fused}
        self.assertEqual(by_label["Sign In"].kind, "Button")
        self.assertEqual(by_label["Sign In"].source, "yolo+ocr")
        self.assertEqual(by_label["Footer"].kind, "text")
        self.assertEqual([e.id for e in fused], [1, 2, 3])

    def test_duplicates_weak_and_oversized_boxes_are_dropped(self):
        big, weak = box("Button", (0, 0, 1000, 800)), box("Button", (10, 10, 60, 40), conf=0.1)
        keep, duplicate = box("Button", (100, 100, 200, 140), conf=0.8), box("Button", (102, 102, 190, 138), conf=0.5)
        self.assertEqual(fuse([big, weak, keep, duplicate], [], (1920, 1080)), [keep])

    def test_a_word_gap_wider_than_a_space_splits_a_line_into_buttons(self):
        quad = lambda left, right: [[left, 0], [right, 0], [right, 20], [left, 20]]
        words = (("Donate", 0.9, quad(0, 45)), ("Create", 0.9, quad(61, 102)), ("account", 0.9, quad(108, 160)))
        self.assertEqual([p[0] for p in _phrases(words)], ["Donate", "Create account"])


class VlmReplyTests(unittest.TestCase):
    def test_replies_seen_from_the_vision_model_still_parse(self):
        junk_after = '{"found": true, "label": "Download", "box\u201d: [803, 185, 872, 210]}: null}  }  }'
        broken_key = '{"found": true, "label": "Sign out", "box\u201d:": [13, 345, 55, 358]'
        for reply, label, box in ((junk_after, "Download", [803, 185, 872, 210]), (broken_key, "Sign out", [13, 345, 55, 358])):
            located = parse_located(reply)
            self.assertEqual((located.found, located.label, located.box), (True, label, box))
        self.assertFalse(parse_located('{"found": false, "label": "", "box": []}').found)
        with self.assertRaises(ModelError):
            parse_located("no json here")


class ResolveTests(unittest.TestCase):
    def resolve(self, ask, scene, llm=None, run=None):
        return Perception(llm=llm).resolve(scene, "do it", [], ask, 255, run)

    def test_a_marked_element_is_returned_without_asking_a_vision_model(self):
        scene = scene_with([box("Button", (100, 100, 200, 140), label="OK"), box("Button", (300, 100, 400, 140), label="Cancel")])
        llm = FakeLlm(Located())
        self.assertEqual(self.resolve(FakeAsk("m2"), scene, llm).label, "Cancel")
        self.assertEqual(llm.calls, 0)

    def test_the_decision_model_sees_both_images_and_every_mark(self):
        scene = scene_with([box("Button", (100, 100, 200, 140), label="OK")])
        ask = FakeAsk("not_on_screen")
        self.assertIsNone(self.resolve(ask, scene))
        images, criteria = ask.asked[0]
        self.assertEqual((len(images), set(criteria)), (2, {"m1", "need_vlm", "not_on_screen"}))

    def test_a_missing_element_is_added_in_desktop_pixels_and_keeps_old_ids(self):
        scene = scene_with([box("Button", (100, 100, 200, 140), label="OK")], origin=(-1920, 0))
        located = Located(found=True, label="gear", box=[640, 360, 700, 400])  # image is sent at 1280x720, scale 2/3
        element = self.resolve(FakeAsk("need_vlm"), scene, FakeLlm(located))
        self.assertEqual((element.id, element.source, element.bbox), (2, "vlm", (960 - 1920, 540, 1050 - 1920, 600)))
        self.assertEqual(scene.get(1).label, "OK")

    def test_the_vision_call_is_a_recorded_step_and_a_failed_one_gives_none(self):
        scene = scene_with([box("Button", (100, 100, 200, 140))])
        located = Located(found=True, label="gear", box=[640, 360, 700, 400])
        with TemporaryDirectory() as root:
            run = Run("x", root=root)
            self.resolve(FakeAsk("need_vlm"), scene, FakeLlm(located), run)
            self.assertEqual((run.steps[0].kind, run.steps[0].label, run.steps[0].level), ("vision_find", "gear", "1B"))
            self.assertIsNone(self.resolve(FakeAsk("need_vlm"), scene, FakeLlm(error=ModelError("rate limited")), run))
            finds = [step for step in run.steps if step.kind == "vision_find"]
            self.assertEqual(finds[1].status, "failed")
            marked = [step for step in run.steps if step.kind == "element_marked"]
            self.assertEqual((len(marked), marked[0].label, marked[1].label.startswith("no box")), (2, "m2 gear", True))
            self.assertEqual((run.directory / marked[0].screenshot).exists(), True)  # the annotated image is in the run's logs
        self.assertEqual(len(scene.elements), 2)  # only the first, successful call added the gear

    def test_the_chosen_box_is_green_and_the_others_keep_their_colours(self):
        from PIL import Image
        from app.perception import marks
        image = Image.new("RGB", (400, 200), "white")
        first, second = box("Button", (20, 40, 120, 100)), box("Button", (200, 40, 300, 100))
        first.id, second.id = 1, 2
        marked = marks.draw_marks(image, [first, second], (0, 0), 1.0, chosen=second)
        self.assertEqual((marked.getpixel((20, 70)), marked.getpixel((200, 70)), marked.getpixel((250, 70))),
                         (marks.MARK_COLOR, marks.CHOSEN_COLOR, marked.getpixel((250, 70))))
        self.assertNotEqual(marked.getpixel((250, 70)), (255, 255, 255))  # the chosen box is filled see-through, not left blank


class UiaFusionTests(unittest.TestCase):
    def test_a_control_replaces_the_yolo_box_on_the_same_spot_and_keeps_its_name(self):
        control = Element("Button", "Seven", (100, 100, 200, 140), 1.0, "uia")
        yolo, other = box("Button", (102, 102, 198, 138)), box("Button", (500, 100, 600, 140))
        text = Element("text", "7", (130, 110, 150, 130), 0.9, "ocr")
        fused = fuse([yolo, other], [text], (1920, 1080), [control])
        self.assertEqual([(e.source, e.label) for e in fused], [("uia", "Seven"), ("yolo", "")])

    def test_an_unchanged_area_reuses_the_last_scan_and_a_changed_one_scans_again(self):
        class Counting:
            calls = 0

            def detect(self, rgb):
                Counting.calls += 1
                return []

        perception = Perception(yolo=Counting(), ocr=Counting())
        area = (0, 0, 100, 100)
        first = perception.scan(png(), (0, 0), area=area)
        self.assertIs(perception.scan(png(), (0, 0), area=area), first)
        changed = Image.new("RGB", (1920, 1080), (30, 30, 30))
        changed.paste((255, 255, 255), (10, 10, 60, 60))
        buffer = BytesIO()
        changed.save(buffer, format="PNG")
        self.assertIsNot(perception.scan(buffer.getvalue(), (0, 0), area=area), first)


if __name__ == "__main__":
    unittest.main()
