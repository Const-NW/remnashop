"""Local subscription guard. Input: trusted Caddy JSON lines, never client forwarded IPs."""

import argparse
import ipaddress
import json
import os
from pathlib import Path
import re
import socketserver
import subprocess
import sys
import threading
import time
from urllib.parse import unquote

JAILS = tuple(f"remnashop-subscriptions-{i}" for i in (1, 2, 3))
RULES = (
    re.compile(
        r"/(?:\.env(?:[./]|$)|\.git/|\.aws/credentials|\.ssh/|credentials\.json$)"
    ),
    re.compile(
        r"/(?:wp-(?:admin|content|includes|config|login)|xmlrpc\.php|wordpress/)"
    ),
    re.compile(r"/(?:phpinfo\.php|actuator/(?:env|heapdump)|server-status|phpmyadmin)"),
    re.compile(r"/\.\./"),
)


def address(value):
    if not isinstance(value, str) or "%" in value:
        raise ValueError
    ip = ipaddress.ip_address(value)
    return str(getattr(ip, "ipv4_mapped", None) or ip)


def client(jail, verb, *args):
    return subprocess.check_output(
        ["/usr/bin/fail2ban-client", verb, jail, *args], timeout=3, text=True
    ).strip()


class Guard:
    def __init__(self, host, state, armed=False, safe=()):
        self.host, self.state, self.armed = host, state, armed
        self.safe = {address(ip) for ip in safe}
        self.lock = threading.Lock()
        self.pending = {}
        self.last = 0
        self.data = (
            json.loads(state.read_text())
            if state.exists()
            else {
                "revision": 0,
                "history": [],
                "policy": {
                    "mode": "observe",
                    "threshold": 5,
                    "durations": [60, 1440, 10080],
                    "window": 120,
                    "allow": [],
                },
            }
        )
        # A restart always requires explicit re-arming in the dashboard.
        self.data["policy"]["mode"] = "observe"
        self.data.setdefault("tiers", {})
        self.policy_revision = self.data["revision"] + 1
        self.save()

    def save(self):
        self.data["revision"] += 1
        temp = self.state.with_suffix(".tmp")
        temp.write_text(json.dumps(self.data))
        temp.replace(self.state)

    def record(self, ip, reason, now, expiry, simulated, actor=0):
        row = dict(
            ip=ip, reason=reason, at=now, until=expiry, simulated=simulated, actor=actor
        )
        if reason in ("scanner", "python"):
            tiers = self.data["tiers"]
            key = f"{int(simulated)}:{ip}"
            strikes = tiers.get(key, [0, 0, 0])
            count = strikes[0] if strikes[1] >= now - 30 * 86400 else 0
            tiers[key] = [min(2, count + 1), now, expiry]
            if len(tiers) > 10000:
                del tiers[min(tiers, key=lambda k: tiers[k][1])]
        if reason in ("policy", "failure"):
            self.policy_revision = self.data["revision"] + 1
        self.data["history"] = [row, *self.data["history"][:999]]
        self.save()
        print(json.dumps(row), file=sys.stderr, flush=True)

    def check_action(self, jail):
        if client(jail, "get", "actions").splitlines()[1:] != ["remnashop-only"]:
            raise RuntimeError("Unexpected jail actions")

    def banned(self):
        return {
            address(x): jail
            for jail in JAILS
            for x in client(jail, "get", "banip").split()
        }

    def control(self, request):
        actor, cmd = request["actor"], request["command"]
        if type(actor) is not int or actor <= 0:
            raise ValueError
        now = int(time.time())
        if cmd is not None:
            policy, release = cmd["policy"], cmd["release"]
            # Incoming incidents must not prevent an operator from stopping enforcement.
            # Keep release bound to the exact observed generation of the ban.
            if release is not None and cmd["revision"] != self.data["revision"]:
                raise ValueError
            if not self.policy_revision <= cmd["revision"] <= self.data["revision"]:
                raise ValueError
            if (policy is None) == (release is None):
                raise ValueError
            if policy is not None:
                mode = policy["mode"]
                if mode not in ("observe", "enforce") or (
                    mode == "enforce" and not self.armed
                ):
                    raise ValueError
                threshold, window = policy["threshold"], policy["window"]
                if not (3 <= threshold <= 50 and 10 <= window <= 600):
                    raise ValueError
                allow = sorted({address(x) for x in policy["allow"]})
                if len(allow) > 128:
                    raise ValueError
                durations = policy["durations"]
                if (
                    len(durations) != 3
                    or durations != sorted(durations)
                    or any(type(v) is not int or not 1 <= v <= 10080 for v in durations)
                ):
                    raise ValueError
                if mode == "enforce":
                    for jail in JAILS:
                        self.check_action(jail)
                    occupied = set(self.banned().values())
                    for jail, minutes in zip(JAILS, durations):
                        if (
                            jail in occupied
                            and int(client(jail, "get", "bantime")) != minutes * 60
                        ):
                            raise ValueError
                self.data["policy"] = dict(
                    mode=mode,
                    threshold=threshold,
                    window=window,
                    allow=allow,
                    durations=durations,
                )
                self.pending.clear()
                self.record("0.0.0.0", "policy", now, now, mode == "observe", actor)
            else:
                ip = address(release)
                jail = self.banned().get(ip) if self.armed else None
                if not jail:
                    raise ValueError
                self.check_action(jail)
                client(jail, "set", "unbanip", ip)
                if ip in self.banned():
                    raise RuntimeError
                self.record(ip, "release", now, now, False, actor)
        active = []
        available = self.armed
        if self.armed:
            try:
                for jail in JAILS:
                    self.check_action(jail)
                banned = self.banned()
            except (RuntimeError, OSError, ValueError, subprocess.SubprocessError):
                available = False
                banned = set()
                if self.data["policy"]["mode"] == "enforce":
                    self.data["policy"]["mode"] = "observe"
                    self.record("0.0.0.0", "failure", now, now, False)
            for ip in sorted(banned):
                entry = next(
                    (
                        e
                        for e in self.data["history"]
                        if e["ip"] == ip
                        and not e["simulated"]
                        and e["reason"] in ("scanner", "python")
                        and e["until"] > now
                    ),
                    None,
                )
                active.append(
                    entry
                    or dict(
                        ip=ip,
                        reason="external",
                        at=0,
                        until=0,
                        simulated=False,
                        actor=0,
                    )
                )
        return {
            "policy": self.data["policy"],
            "history": self.data["history"],
            "revision": self.data["revision"],
            "armed": available,
            "active": active,
            "last_event": self.last,
        }

    def feed(self, event, now):
        req = event["request"]
        if req["host"] != self.host or not now - 30 <= event["ts"] <= now + 2:
            return
        self.last = now
        ip = address(req["remote_ip"])
        p = self.data["policy"]
        if (
            not ipaddress.ip_address(ip).is_global
            or ip in self.safe
            or ip in p["allow"]
        ):
            return
        simulated = p["mode"] == "observe" or not self.armed
        tier, last, until = self.data["tiers"].get(f"{int(simulated)}:{ip}", [0, 0, 0])
        if simulated and until > now:
            return
        if last < now - 30 * 86400:
            tier = 0
        headers = req.get("headers") or {}
        python = any(
            k.lower() == "user-agent" and "python" in str(v).lower()
            for k, v in headers.items()
        )
        if not python:
            path = unquote(req["uri"].partition("?")[0]).lower().replace("\\", "/")
            path = re.sub("/+", "/", path).rstrip("/")
            if event["status"] not in (403, 404, 502) or path.startswith(
                ("/geo/", "/ru1/")
            ):
                return
            rule = next((i for i, r in enumerate(RULES) if r.search(path)), None)
            if rule is None:
                return
            if len(self.pending) >= 4096 and ip not in self.pending:
                self.pending.pop(next(iter(self.pending)))
            bucket = {
                k: v
                for k, v in self.pending.get(ip, {}).items()
                if v[0] >= now - p["window"]
            }
            bucket.setdefault(hash(path), (now, rule))
            if len(bucket) > 128:
                bucket.pop(next(iter(bucket)))
            self.pending[ip] = bucket
            kinds = {v[1] for v in bucket.values()}
            if len(bucket) < p["threshold"] or (len(kinds) < 2 and 0 not in kinds):
                return
            del self.pending[ip]
        duration = p["durations"][tier] * 60
        if not simulated:
            try:
                active = self.banned()
                if ip in active:
                    return
                jail = JAILS[tier]
                self.check_action(jail)
                # Fail2ban applies the jail default to existing manual tickets too.
                if jail not in active.values():
                    client(jail, "set", "bantime", str(duration))
                if int(client(jail, "get", "bantime")) != duration:
                    raise RuntimeError("Duration differs on a nonempty tier")
                client(jail, "set", "banip", ip)
                if ip not in self.banned():
                    raise RuntimeError
            except (ValueError, RuntimeError, OSError, subprocess.SubprocessError):
                self.data["policy"]["mode"] = "observe"
                self.record(ip, "failure", now, now, False)
                raise
        self.record(
            ip, "python" if python else "scanner", now, now + duration, simulated
        )


class Control(socketserver.StreamRequestHandler):
    def handle(self):
        self.connection.settimeout(4)
        try:
            request = json.loads(self.rfile.readline(16384))
            with self.server.guard.lock:
                response = self.server.guard.control(request)
        except (
            ValueError,
            KeyError,
            TypeError,
            RuntimeError,
            OSError,
            subprocess.SubprocessError,
        ):
            response = {}
        self.wfile.write(json.dumps(response).encode() + b"\n")


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("--host", required=True)
    parser.add_argument("--allow", action="append", default=[])
    parser.add_argument("--permit-enforcement", action="store_true")
    args = parser.parse_args()
    os.umask(0o077)
    guard = Guard(
        args.host,
        Path("/var/lib/remnashop-guard/state.json"),
        args.permit_enforcement,
        args.allow,
    )
    sock = Path("/run/remnashop-guard/control.sock")
    if sock.is_socket():
        sock.unlink()
    with socketserver.UnixStreamServer(str(sock), Control) as server:
        server.guard = guard
        sock.chmod(0o660)
        threading.Thread(target=server.serve_forever, daemon=True).start()
        for line in sys.stdin:
            try:
                with guard.lock:
                    guard.feed(json.loads(line), int(time.time()))
            except (
                KeyError,
                TypeError,
                ValueError,
                RuntimeError,
                subprocess.SubprocessError,
            ):
                print("Rejected guard input or action", file=sys.stderr)
