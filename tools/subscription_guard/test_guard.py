import tempfile
import json
import time
import io
from contextlib import redirect_stderr
import unittest
from pathlib import Path
from unittest.mock import patch

from guard import Guard, run_stream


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
        self.g.markers = self.path.parent / "markers"
        self.g.markers.mkdir()
        self.calls = []
        self.active = {}
        self.times = {}
        mock = patch("guard.client", side_effect=self.client)
        mock.start()
        self.addCleanup(mock.stop)

    def client(self, jail, verb, action, *args):
        self.calls.append((verb, action, *args))
        if action == "actions":
            return "actions:\nremnashop-only"
        if action == "bantime":
            if verb == "set":
                self.times[jail] = args[0]
            return self.times[jail]
        if verb == "get":
            return " ".join(ip for ip, tier in self.active.items() if jail == tier)
        if action == "banip":
            (self.g.markers / args[0]).touch()
            self.active[args[0]] = jail
        if action == "unbanip":
            (self.g.markers / args[0]).unlink()
            del self.active[args[0]]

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

    def test_first_probe_policy(self):
        self.g.armed = True
        self.g.data["policy"].update(threshold=1, durations=[1440, 10080, 43200])
        self.update()
        self.event["request"]["headers"] = {}
        self.event["status"] = 502
        for path in [
            "/broken-token",
            "/?x=.env",
            "/adminuser",
            "/geo/config.json",
            "/ru1/wp-admin",
            "/notphp.phpx",
        ]:
            self.event["request"]["uri"] = path
            self.g.feed(self.event, 100)
            self.assertFalse(self.active)
        for i, path in enumerate(
            [
                "/.env",
                "/.git",
                "/config.yml",
                "/wp-login.php",
                "/test.php",
                "/admin",
                "/%252eenv",
                "/administrator",
            ]
        ):
            self.event["request"]["uri"] = path
            self.g.feed(self.event, 100)
            self.assertEqual(len(self.active), 1)
            self.assertEqual(
                int(self.times[self.active["8.8.8.8"]]),
                [86400, 604800, 2592000][min(i, 2)],
            )
            self.assertFalse(self.update("8.8.8.8")["active"])

    def test_restart_drain_and_resume(self):
        from guard import follow

        self.g.armed = True
        self.update()
        log = self.path.parent / "access.jsonl"
        log.write_text(json.dumps(self.event) + "\n")
        for _ in range(2):
            self.g = Guard("sub.example", self.path, True)
            self.g.markers = self.path.parent / "markers"
            self.assertEqual(self.g.data["policy"]["mode"], "observe")
        follow(self.g, log, once=True, caddy=True)
        self.assertTrue(self.g.data["history"][0]["simulated"])
        self.assertFalse(self.active)
        self.assertEqual(self.g.data["policy"]["mode"], "enforce")
        self.g.feed(self.event, 100)
        self.assertIn("8.8.8.8", self.active)
        self.update("8.8.8.8")
        log.rename(log.parent / "access-2026-11-01T00-00-00.000.jsonl")
        log.write_text(json.dumps(self.event) + "\n")
        self.g = Guard("sub.example", self.path, True)
        self.g.markers = self.path.parent / "markers"
        follow(self.g, log, once=True, caddy=True)
        self.assertEqual(self.g.counters["processed"], 2)
        self.assertFalse(self.active)
        self.assertEqual(self.g.data["policy"]["mode"], "enforce")

    def test_stay_safe_on_restart(self):
        self.g.armed = True
        self.update()
        original = self.path.read_bytes()
        for host, armed in [("sub.example", False), ("different.example", True)]:
            self.path.write_bytes(original)
            g = Guard(host, self.path, armed)
            g.finish_recovery()
            self.assertEqual(g.data["policy"]["mode"], "observe")
        self.path.write_bytes(original)
        g = Guard("sub.example", self.path, True)
        with patch("guard.client", side_effect=OSError):
            g.finish_recovery()
        self.assertEqual(g.data["policy"]["mode"], "observe")
        self.assertNotIn("resume_host", g.data)
        self.path.write_bytes(original)
        g = Guard("sub.example", self.path, True)
        g.recovering = True
        g.control(
            dict(
                actor=1,
                command=dict(
                    policy=g.data["policy"], release=None, revision=g.data["revision"]
                ),
            )
        )
        g.finish_recovery()
        self.assertEqual(g.data["policy"]["mode"], "observe")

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

    def test_durations_are_isolated(self):
        self.g.armed = True
        self.update()
        self.g.feed(self.event, 100)
        self.event["request"]["remote_ip"] = "1.1.1.1"
        self.g.feed(self.event, 100)
        self.update("1.1.1.1")
        self.g.feed(self.event, 101)
        self.assertEqual(self.times[self.active["8.8.8.8"]], "3600")
        self.assertEqual(self.times[self.active["1.1.1.1"]], "86400")

    def test_proxy_mismatch_stops_actions(self):
        self.g.armed = True
        self.update()
        self.event["request"]["client_ip"] = "1.1.1.1"
        self.g.feed(self.event, 100)
        self.assertFalse(self.active)
        self.assertEqual(self.g.data["policy"]["mode"], "observe")

    def test_orphan_requires_two_checks(self):
        self.g.armed = True
        self.update()
        self.g.feed(self.event, 100)
        self.active.clear()
        for exists in [True, False]:
            self.g.control(dict(actor=1, command=None))
            self.assertEqual((self.g.markers / "8.8.8.8").exists(), exists)

    def test_ambiguous_owner_omitted(self):
        from project_accounts import project

        user = dict(panel_id=1, user_id=2, status="ACTIVE")
        request = dict(panel_id=1, ip="192.0.2.1", seen=120)
        self.assertEqual(project([user, user], [request], 121)["by_ip"], {})
        self.assertEqual(
            project([user], [request], 121)["by_ip"]["192.0.2.1"][0]["user_id"], 2
        )

    def test_pressure_drains_in_order_and_flushes_partial_batch(self):
        now = time.time()
        ips = [f"8.9.{i // 256}.{i % 256}" for i in range(3000)]

        def stream():
            for ip in ips:
                self.event["ts"] = now
                self.event["request"]["remote_ip"] = ip
                yield json.dumps(self.event) + "\n"

        output = io.StringIO()
        with redirect_stderr(output):
            run_stream(self.g, stream(), capacity=1)
        self.assertGreater(self.g.counters["backpressure"], 0)
        self.assertEqual(self.g.counters["processed"], len(ips))
        self.assertEqual(self.g.counters["dropped"], 0)
        self.assertEqual(self.g.counters["stale"], 0)
        self.assertEqual(
            [json.loads(line)["ip"] for line in output.getvalue().splitlines()], ips
        )
        saved = json.loads(self.path.read_text())
        self.assertEqual(len(saved["tiers"]), len(ips))
        self.assertEqual(saved["history"][0]["ip"], ips[-1])
        self.assertFalse(self.calls)

    def test_input_failure_drains_before_propagating(self):
        def broken():
            yield json.dumps({**self.event, "ts": time.time()})
            raise OSError("input closed")

        with self.assertRaises(OSError):
            run_stream(self.g, broken(), capacity=1)
        self.assertEqual(self.g.counters["processed"], 1)
        self.assertEqual(len(json.loads(self.path.read_text())["history"]), 1)
