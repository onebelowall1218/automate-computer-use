import requests


class ModelError(RuntimeError):
    """A model service answered, but not with something usable."""


GUARDED_ERRORS = (ModelError, requests.RequestException, RuntimeError)  # a model call failed; callers degrade instead of crashing
