from abc import ABC, abstractmethod


class Detector(ABC):
    """Finds elements in an RGB image (HxWx3 uint8); boxes are in the image's own pixels."""

    @abstractmethod
    def detect(self, rgb) -> list:
        """Return a list of Element, ids unset."""
