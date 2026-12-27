import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from guard import Guard


class GuardTest(unittest.TestCase):
    def setUp(self):
        directory = tempfile.TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        self.path = Path(directory.name) / "test.json"
        self.g = Guard("sub.example", self.path)
        self.event = dict(
            ts=100,
            status=200,
            request=dict(
                host="sub.example",
                remote_ip="8.8.8.8",
                headers={"User-Agent": ["Python/3"]},
                uri="/",
            ),
        )
        self.calls = []
        self.active = set()
        mock = patch("guard.client", side_effect=self.client)
        mock.start()
        self.addCleanup(mock.stop)

    def client(self, verb, action, *args):
        self.calls.append((verb, action, *args))
        if action == "actions":
            return "actions:\nremnashop-only"
        if verb == "get":
            return " ".join(self.active)
        if action == "banip":
            self.active.add(args[0])
        if action == "unbanip":
            self.active.remove(args[0])

    def update(self, release=None):
        policy = {**self.g.data["policy"], "mode": "enforce"} if not release else None
        return self.g.control(
            dict(
                actor=1,
                command=dict(
                    policy=policy, release=release, revision=self.g.data["revision"]
                ),
            )
        )

    def test_observe(self):
        with self.assertRaises(ValueError):
            self.update()
        self.g.feed(self.event, 100)
        self.assertTrue(self.g.data["history"][0]["simulated"])
        self.assertEqual(self.calls, [])

    def test_one_python_and_release(self):
        self.g.armed = True
        self.update()
        self.g.feed(self.event, 100)
        self.assertIn(("set", "banip", "8.8.8.8"), self.calls)
        self.assertIn(("set", "bantime", "3600"), self.calls)
        self.assertFalse(self.update("8.8.8.8")["active"])
        self.g.feed(self.event, 101)
        self.assertIn(("set", "bantime", "86400"), self.calls)
        self.assertEqual(
            Guard("sub.example", self.path, True).data["policy"]["mode"], "observe"
        )

    def test_scope(self):
        for key, value in [("remote_ip", "127.0.0.1"), ("host", "other.example")]:
            self.g.feed(
                {**self.event, "request": {**self.event["request"], key: value}}, 100
            )
        self.g.feed(self.event, 151)
        self.g.data["policy"]["allow"] = ["8.8.8.8"]
        self.g.feed(self.event, 100)
        self.assertFalse(self.g.data["history"])

    def test_scanner(self):
        self.event["request"]["headers"] = {}
        self.event["status"] = 404
        for i in [1, 1, 2, 3, 4, 5]:
            self.event["request"]["uri"] = f"/.env.{i}"
            self.g.feed(self.event, 100)
            self.assertEqual(len(self.g.data["history"]), int(i == 5))

    def test_failure_forces_observation(self):
        self.g.armed = True
        self.update()
        with patch("guard.client", side_effect=OSError):
            report = self.g.control(dict(actor=1, command=None))
        self.assertFalse(report["armed"])
        self.assertEqual(report["policy"]["mode"], "observe")

    def test_journal_rotation_preserves_tiers(self):
        self.g.feed(self.event, 100)
        self.g.data["history"].clear()
        self.event["ts"] = 3800
        self.g.feed(self.event, 3800)
        self.assertEqual(self.g.data["history"][0]["until"], 3800 + 86400)

    def test_reject_unexpected_action(self):
        self.g.armed = True
        with (
            patch("guard.client", return_value="actions:\nother"),
            self.assertRaises(RuntimeError),
        ):
            self.update()

    def test_stop_survives_events_but_not_another_policy_change(self):
        self.g.armed = True
        report = self.update()
        cmd = dict(
            actor=1,
            command=dict(
                policy={**report["policy"], "mode": "observe"},
                release=None,
                revision=report["revision"],
            ),
        )
        self.g.record("192.0.2.1", "scanner", 100, 3700, False)
        self.assertEqual(self.g.control(cmd)["policy"]["mode"], "observe")
        with self.assertRaises(ValueError):
            self.g.control(cmd)
