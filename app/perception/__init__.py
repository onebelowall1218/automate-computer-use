"""UI element perception: YOLO + OCR find and label elements; a decision model picks one; a VLM fills in only a missing one.

Not imported by the rest of the app yet. To integrate: call Perception().scan(), then .resolve(scene, instruction, history),
then click element.center (desktop pixels, same as pointer.click). Needs the perception packages of the root requirements.txt.
The YOLO checkpoint is AGPL-3.0, as is ultralytics: check that licence before shipping.
"""
from app.perception.elements import Element, Scene
from app.perception.perception import Perception
