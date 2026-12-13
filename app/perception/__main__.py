"""Dev tool: python -m app.perception <image.png | --live> [--resolve "step"] [--out DIR]"""
import argparse
import json
import sys
from pathlib import Path

from app.models import decider
from app.perception import Perception, marks

OUT_DIR = Path("temp") / "perception_out"


def _ask(model):
    def ask(images, kind, state, instructions, criteria):
        answer = model.choose(state, images, instructions, criteria)
        return answer.choice, answer.confidence
    return ask


def main(argv=None):
    parser = argparse.ArgumentParser(prog="app.perception")
    parser.add_argument("images", nargs="*", help="screenshot files (omit with --live)")
    parser.add_argument("--live", action="store_true", help="capture the desktop")
    parser.add_argument("--resolve", help="also ask which element this step should act on")
    parser.add_argument("--out", type=Path, default=OUT_DIR)
    args = parser.parse_args(argv)
    args.out.mkdir(parents=True, exist_ok=True)
    perception = Perception()
    model = decider() if args.resolve else None
    jobs = [(None, "live")] if args.live else [(path.read_bytes(), path.stem) for path in map(Path, args.images)]
    for png, name in jobs:
        scene = perception.scan(png)
        print(f"{name}: {len(scene.elements)} elements {scene.timings}")
        if args.resolve:
            element = perception.resolve(scene, args.resolve, [], _ask(model), model.max_choices)
            print("  resolve ->", element.to_dict() if element else None)
        base, scale = marks.model_image(scene.png)
        marks.draw_marks(base, scene.elements, scene.origin, scale).save(args.out / f"{name}_marked.png")
        (args.out / f"{name}.json").write_text(json.dumps(scene.to_dict(), indent=2, ensure_ascii=False), encoding="utf-8")


if __name__ == "__main__":
    sys.exit(main())
