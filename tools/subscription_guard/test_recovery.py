import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import time
import unittest

from guard import Guard, follow

WORKER = """
from pathlib import Path
from guard import Guard,follow
import sys
state=Path(sys.argv[1])
import guard
guard.client=lambda jail,verb,action,*args: "actions:\\nremnashop-only" if action=="actions" else ""
g=Guard("sub.example",state,True)
g.markers=state.parent/"markers"
g.markers.mkdir(exist_ok=True)
follow(g,state.parent/"events",once=True)
"""


@unittest.skipUnless(sys.platform.startswith("linux"), "Linux agent")
class Recovery(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.state = Path(tmp.name) / "state.json"
        self.log = self.state.parent / "events"

    def row(self, i):
        return (
            json.dumps(
                dict(
                    ts=int(time.time()) - 90,
                    status=200,
                    request=dict(
                        host="sub.example",
                        remote_ip=f"8.9.{i // 256}.{i % 256}",
                        uri="/",
                        headers={"User-Agent": ["python"]},
                    ),
                )
            )
            + "\n"
        )

    def worker(self):
        return subprocess.Popen(
            [sys.executable, "-c", WORKER, str(self.state)],
            cwd=Path(__file__).resolve().parent,
            stderr=subprocess.PIPE,
        )

    def test_forced_kill_and_resume(self):
        n = int(os.getenv("GUARD_TEST_EVENTS", "3000"))
        self.log.write_text("".join(self.row(i) for i in range(n // 2)))
        g = Guard("sub.example", self.state, True)
        g.data["policy"]["mode"] = "enforce"
        g.data["policy_host"] = g.host
        g.save()
        start = n // 2
        for step in range(3):
            with self.worker() as p:
                for _ in range(350):
                    self.assertIn(b'"reason": "python"', p.stderr.readline())
                p.kill()
                self.assertEqual(p.wait(timeout=10), -9)
            end = n // 2 + (n - n // 2) * (step + 1) // 3
            with self.log.open("a") as source:
                source.writelines(self.row(i) for i in range(start, end))
            start = end
        with self.worker() as p:
            _, err = p.communicate(timeout=90)
            self.assertEqual(p.returncode, 0, err[-400:])
        state = json.loads(self.state.read_text())
        saved = state["journal"]
        self.assertEqual(saved["cursor"]["offset"], self.log.stat().st_size)
        self.assertEqual(saved["counters"]["received"], n)
        self.assertEqual(saved["counters"]["processed"], n)
        for key in ("invalid", "stale", "dropped"):
            self.assertEqual(saved["counters"][key], 0)
        self.assertEqual(state["policy"]["mode"], "enforce")
        self.assertEqual(
            set(state["tiers"]),
            {f"1:8.9.{i // 256}.{i % 256}" for i in range(max(0, n - 10000), n)},
        )
        self.assertEqual(len(state["history"]), min(n, 1000))
        self.assertTrue(all(row[0] == 1 for row in state["tiers"].values()))

    def test_partial_line_rotation_and_truncation(self):
        def replay():
            g = Guard("sub.example", self.state)
            follow(g, self.log, once=True)
            return g.counters["processed"]

        self.log.write_text(self.row(1) + self.row(2)[:-1])
        self.assertEqual(replay(), 1)
        with self.log.open("a") as f:
            f.write("\n")
        self.log.rename(self.log.with_suffix(".2"))
        self.log.with_suffix(".1").write_text(self.row(3))
        self.log.write_text(self.row(4))
        self.assertEqual(replay(), 4)
        self.assertEqual(replay(), 4)
        self.log.write_text("")
        with self.assertRaises(RuntimeError):
            replay()

    def test_pending_scan_survives_restart(self):
        now = int(time.time())

        def probe(i):
            return (
                json.dumps(
                    dict(
                        ts=now,
                        status=404,
                        request=dict(
                            host="sub.example", remote_ip="8.8.8.8", uri=f"/.env.{i}"
                        ),
                    )
                )
                + "\n"
            )

        self.log.write_text("".join(probe(i) for i in range(4)))
        with self.worker() as p:
            _, err = p.communicate(timeout=15)
            self.assertEqual(p.returncode, 0, err[-200:])
        with self.log.open("a") as f:
            f.write(probe(1))
            f.write(probe(5))
        self.assertFalse(json.loads(self.state.read_text())["history"])
        with self.worker() as p:
            _, err = p.communicate(timeout=15)
            self.assertEqual(p.returncode, 0, err[-200:])
        state = json.loads(self.state.read_text())
        self.assertEqual([e["reason"] for e in state["history"]], ["scanner"])
        self.assertFalse(state["journal"]["pending"])
