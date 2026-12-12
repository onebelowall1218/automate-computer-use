import json

import requests

DEFAULT_URL = "http://127.0.0.1:8000"
AGENT_TIMEOUT = 600
STREAM_TIMEOUT = (10, 60)  # connect, then silence between server keep-alives


class ConsoleApi:
    """Thin client for the agent endpoints the console needs."""

    def __init__(self, base_url=DEFAULT_URL):
        self.base_url = base_url.rstrip("/")

    def start(self, instruction, max_steps=None):
        return self._post("/agent/run", {"instruction": instruction, "background": True, **({"max_steps": max_steps} if max_steps else {})})

    def respond(self, run_id, choice_id=None, text=None):
        answer = {"choice_id": choice_id, "text": text, "background": True}
        return self._post(f"/agent/runs/{run_id}/respond", answer)

    def stream(self, run_id, after=0):
        """Yield the run's events, in order, until it finishes or needs a human."""
        url = f"{self.base_url}/agent/runs/{run_id}/events"
        with requests.get(url, params={"after": after}, stream=True, timeout=STREAM_TIMEOUT) as response:
            response.raise_for_status()
            for line in response.iter_lines(decode_unicode=True):
                if line and line.startswith("data: "):
                    yield json.loads(line[6:])

    def pending(self):
        response = requests.get(f"{self.base_url}/agent/runs", timeout=10)
        response.raise_for_status()
        runs = response.json()["runs"]
        return [run for run in runs if run["status"] == "awaiting_human"]

    def _post(self, path, body):
        response = requests.post(f"{self.base_url}{path}", json=body, timeout=AGENT_TIMEOUT)
        if not response.ok:
            raise RuntimeError(response.json().get("detail", response.text))
        return response.json()
