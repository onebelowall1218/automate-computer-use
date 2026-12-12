import os
os.environ.setdefault("ACTUATOR", "pattern")  # tests must never move the real pointer
os.environ.setdefault("LLM_GATES", "0")  # gates have their own tests
