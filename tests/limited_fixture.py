import json
import unittest
from dataclasses import dataclass
from threading import Lock
from unittest.mock import patch

from dispatch.delivery import DeliveryClient, DeviceUnavailable, request_json
from dispatch.limited_delivery import LimitedPadClient
from tests.support import ShiftCase


@dataclass(frozen=True)
class PadCall:
    path: str
    body_json: str | None
    query: tuple

    def replay(self, base_url):
        body = json.loads(self.body_json) if self.body_json is not None else None
        return request_json(base_url, self.path, body, query=dict(self.query))


class _RecordingMixin:
    def _record(self, path, body, query):
        recorded = PadCall(path, json.dumps(body) if body is not None else None,
                           tuple((query or {}).items()))
        phase = None
        with self._mutex:
            self._calls.append(recorded)
            if self._loss is not None and self._loss[0] == path:
                _, phase = self._loss
                self._loss = None
        return phase

    def calls(self, path):
        with self._mutex:
            return tuple(call for call in self._calls if call.path == path)

    def lose_next(self, path, *, phase):
        if phase not in ("before", "after"):
            raise ValueError("phase must be before or after")
        with self._mutex:
            if self._loss is not None:
                raise RuntimeError("a simulated loss is already scheduled")
            self._loss = (path, phase)


class RecordedPadClient(_RecordingMixin, DeliveryClient):
    def __init__(self, base_url):
        super().__init__(base_url)
        self._mutex = Lock()
        self._calls = []
        self._loss = None

    def _call(self, path, body=None, *, query=None):
        phase = self._record(path, body, query)
        if phase == "before":
            raise DeviceUnavailable("fixture withheld this request")
        result = super()._call(path, body, query=query)
        if phase == "after":
            raise DeviceUnavailable("fixture discarded this reply")
        return result


class RecordedLimitedPadClient(_RecordingMixin, LimitedPadClient):
    def __init__(self, base_url):
        super().__init__(base_url)
        self._mutex = Lock()
        self._calls = []
        self._loss = None

    def _call(self, path, body=None, *, query=None):
        phase = self._record(path, body, query)
        if phase == "before":
            raise DeviceUnavailable("fixture withheld this limited request")
        result = super()._call(path, body, query=query)
        if phase == "after":
            raise DeviceUnavailable("fixture discarded this limited reply")
        return result


class FixtureSmoke(ShiftCase):
    def setUp(self):
        clients = []

        def record(base_url):
            client = RecordedPadClient(base_url)
            clients.append(client)
            return client

        with patch("dispatch.runtime.DeliveryClient", new=record):
            super().setUp()
        self.probe, = clients
        self.release_sample()

    def test_capture_loss_and_replay_on_ordinary_order(self):
        self.probe.lose_next("/reserve", phase="before")
        first = self.issue("fixture")
        self.assertEqual(first["status"], "pending")
        self.assertIsNone(first["delivery"])
        self.assertEqual(self.slot()["status"], "empty")

        self.probe.lose_next("/deliver", phase="after")
        second = self.issue("fixture")
        self.assertEqual(second["status"], "pending")
        self.assertIsNotNone(second["delivery"])
        effects = self.effects()
        self.assertEqual([(row["order_id"], row["effect_seq"], row["pattern"]) for row in effects],
                         [("fixture", 1, [[0, 200, 2]])])
        call, = self.probe.calls("/deliver")
        self.assertEqual(call.replay(self.shift.pad_url), {"outcome": "replayed", "effect": effects[0]})
        self.assertEqual(self.lookup("fixture")["receipt"]["effect_seq"], 1)
        self.assertEqual(self.effects(), effects)


if __name__ == "__main__":
    unittest.main()
