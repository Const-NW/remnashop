"""Local subscription guard. Input: trusted Caddy JSON lines, never client forwarded IPs."""

import argparse
import hashlib
import ipaddress
import json
import os
from pathlib import Path
import re
import queue
import socketserver
import subprocess
import sys
import threading
import time
from urllib.parse import unquote

JAILS = tuple(f"remnashop-subscriptions-{i}" for i in (1, 2, 3))
FIRST_PROBE = re.compile(
    r"/(?:\.env(?:[./_-]|$)|\.git(?:[./]|$)|wp[-/]|wordpress(?:/|$)|xmlrpc\.php|\.aws/|\.ssh/|\.docker/|\.vscode/|credentials\.|config(?:uration)?(?:[./_-]|$)|appsettings\.|settings\.|web\.config|application\.(properties|ya?ml)|docker-compose\.|\.htaccess|\.npmrc|\.htpasswd|actuator/(env|heapdump)|server-status|\.\./|(?:admin(?:istrator)?|phpmyadmin|adminer|manager|cpanel|webadmin|pma|backend|dashboard)(?:[./_-]|$))|\.php[0-9]?(?:[./]|$)"
)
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


SOCKET_ARGS = ()


def client(jail, verb, *args):
    return subprocess.check_output(
        ["/usr/bin/fail2ban-client", *SOCKET_ARGS, verb, jail, *args],
        timeout=3,
        text=True,
    ).strip()


class Guard:
    def __init__(self, host, state, armed=False, safe=()):
        self.host, self.state, self.armed = host, state, armed
        self.safe = {address(ip) for ip in safe}
        self.lock = threading.Lock()
        self.pending = {}
        self.markers = Path("/run/remnashop-denied")
        self.counters = dict(received=0, dropped=0, stale=0, invalid=0, processed=0)
        self.overload = threading.Event()
        self.counters["backpressure"] = 0
        self.cursor = None
        self.in_record = False
        self.recovering = False
        self.unsaved = 0
        self.last_flush = time.monotonic()
        self.orphans = set()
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
        # Persist intent across a second crash during recovery. Never enforce backlog.
        previous = self.data.get("journal", {}).get("cursor", {}).get("source", [])
        if self.data["policy"]["mode"] == "enforce":
            self.data["resume_host"] = self.data.get("policy_host") or (
                previous[-1] if previous else None
            )
        if not self.armed or self.data.get("resume_host") != self.host:
            self.data.pop("resume_host", None)
        self.data["policy"]["mode"] = "observe"
        self.data.setdefault("tiers", {})
        self.policy_revision = self.data["revision"] + 1
        self.save()

    def save(self, batch=False):
        self.data["revision"] += 1
        self.unsaved += 1
        if not batch or self.unsaved >= 256:
            self.flush()

    def flush(self):
        if self.in_record or not self.unsaved:
            return
        temp = self.state.with_suffix(".tmp")
        if self.cursor is not None:
            self.data["journal"] = dict(
                cursor=self.cursor,
                pending=self.pending,
                counters=self.counters,
                last=self.last,
            )
        with temp.open("w") as out:
            out.write(json.dumps(self.data))
            out.flush()
            os.fsync(out.fileno())
        temp.replace(self.state)
        directory = os.open(self.state.parent, os.O_DIRECTORY)
        try:
            os.fsync(directory)
        finally:
            os.close(directory)
        self.unsaved = 0
        self.last_flush = time.monotonic()

    def record(self, ip, reason, now, expiry, simulated, actor=0):
        row = dict(
            ip=ip, reason=reason, at=now, until=expiry, simulated=simulated, actor=actor
        )
        if reason in ("scanner", "python"):
            tiers = self.data["tiers"]
            key = f"{int(simulated)}:{ip}"
            strikes = tiers.get(key, [0, 0, 0])
            count = strikes[0] if strikes[1] >= now - 30 * 86400 else 0
            tiers.pop(key, None)
            tiers[key] = [min(2, count + 1), now, expiry]
            if len(tiers) > 10000:
                del tiers[next(iter(tiers))]
        if reason in ("policy", "failure"):
            self.policy_revision = self.data["revision"] + 1
        self.data["history"] = [row, *self.data["history"][:999]]
        self.save(batch=simulated and reason in ("scanner", "python"))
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

    def verify(self, banned):
        # This directory is dedicated to these three jails, never follow links.
        files = {
            f.name for f in self.markers.iterdir() if f.is_file() and not f.is_symlink()
        }
        extra = files - set(banned)
        for ip in self.orphans & extra:
            # Delete only canonical markers from recorded bans, after two complete reads.
            if (
                f"0:{ip}" in self.data["tiers"]
                and address(ip) == ip
                and ip not in self.banned()
            ):
                (self.markers / ip).unlink(missing_ok=True)
                extra.discard(ip)
        self.orphans = extra
        if extra or set(banned) - files:
            raise RuntimeError("Marker mismatch")

    def stop(self, now):
        if (
            self.data.pop("resume_host", None)
            or self.data["policy"]["mode"] == "enforce"
        ):
            self.data["policy"]["mode"] = "observe"
            self.record("0.0.0.0", "failure", now, now, False)

    def check_marker(self, ip, present):
        for _ in range(15):
            if (self.markers / ip).is_file() == present:
                return
            time.sleep(0.1)
        raise RuntimeError("Marker not synchronized")

    def associations(self, active, now):
        # Trusted, optional projection. Never use these correlations to enforce.
        try:
            with (self.state.parent / "accounts.json").open("rb") as stream:
                source = json.loads(stream.read(4194305))
            if not now - 300 <= source["at"] <= now:
                return {}
            result = {}
            for item in active:
                ip = item["ip"]
                if not item["at"]:
                    continue
                peers = source["by_ip"].get(ip, [])
                if peers and len(peers) <= 25:
                    result[ip] = [
                        row for row in peers if abs(row["seen"] - item["at"]) <= 86400
                    ]
            return result
        except (OSError, KeyError, TypeError, ValueError, AttributeError):
            return {}

    def validate_policy(self, policy):
        mode = policy["mode"]
        if mode not in ("observe", "enforce") or (
            mode == "enforce" and (not self.armed or self.recovering)
        ):
            raise ValueError
        threshold, window = policy["threshold"], policy["window"]
        if not (1 <= threshold <= 50 and 10 <= window <= 600):
            raise ValueError
        allow = sorted({address(x) for x in policy["allow"]})
        if len(allow) > 128:
            raise ValueError
        durations = policy["durations"]
        if (
            len(durations) != 3
            or durations != sorted(durations)
            or any(type(v) is not int or not 1 <= v <= 43200 for v in durations)
        ):
            raise ValueError
        if mode == "enforce":
            for jail in JAILS:
                self.check_action(jail)
            membership = self.banned()
            self.verify(membership)
            occupied = set(membership.values())
            for jail, minutes in zip(JAILS, durations):
                if (
                    jail in occupied
                    and int(client(jail, "get", "bantime")) != minutes * 60
                ):
                    raise ValueError
        return dict(
            mode=mode,
            threshold=threshold,
            window=window,
            allow=allow,
            durations=durations,
        )

    def finish_recovery(self):
        self.recovering = False
        if not self.data.pop("resume_host", None):
            return
        # Recheck permissions, jail actions, marker consistency and durations.
        self.pending.clear()
        self.policy_revision = self.data["revision"] + 1
        try:
            self.data["policy"] = self.validate_policy(
                {**self.data["policy"], "mode": "enforce"}
            )
        except (
            ValueError,
            TypeError,
            KeyError,
            RuntimeError,
            OSError,
            subprocess.SubprocessError,
        ):
            now = int(time.time())
            self.record("0.0.0.0", "failure", now, now, False)
        else:
            self.save()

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
                self.data["policy"] = self.validate_policy(policy)
                self.data["policy_host"] = self.host
                self.data.pop("resume_host", None)
                self.pending.clear()
                self.record(
                    "0.0.0.0", "policy", now, now, policy["mode"] == "observe", actor
                )
            else:
                ip = address(release)
                jail = self.banned().get(ip) if self.armed else None
                if not jail:
                    raise ValueError
                self.check_action(jail)
                client(jail, "set", "unbanip", ip)
                if ip in self.banned():
                    raise RuntimeError
                self.check_marker(ip, False)
                self.record(ip, "release", now, now, False, actor)
        active = []
        available = self.armed and not self.recovering
        if self.armed:
            try:
                for jail in JAILS:
                    self.check_action(jail)
                banned = self.banned()
                self.verify(banned)
            except (RuntimeError, OSError, ValueError, subprocess.SubprocessError):
                available = False
                banned = set()
                if (
                    self.data.pop("resume_host", None)
                    or self.data["policy"]["mode"] == "enforce"
                ):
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
            "accounts": self.associations(active, now)
            if request.get("details")
            else {},
            "metrics": self.counters,
        }

    def feed(self, event, now):
        req = event["request"]
        if req["host"] != self.host:
            return
        if not now - 30 <= event["ts"] <= now + 2:
            self.counters["stale"] += 1
            self.stop(now)
            return
        if req.get("client_ip") and address(req["client_ip"]) != address(
            req["remote_ip"]
        ):
            self.stop(now)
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
            if p["threshold"] == 1:
                if (
                    not FIRST_PROBE.search(unquote(path).lower() + "/")
                    and event.get("sg_probe") != "yes"
                ):
                    return
            else:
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
                bucket.setdefault(
                    hashlib.sha256(path.encode()).hexdigest(), (now, rule)
                )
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
                self.check_marker(ip, True)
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


def run_stream(guard, stream, capacity=2048):
    backlog = queue.Queue(maxsize=capacity)
    errors = []

    def collect():
        try:
            for line in stream:
                guard.counters["received"] += 1
                if len(line) > 65536:
                    guard.counters["dropped"] += 1
                    guard.overload.set()
                    continue
                try:
                    backlog.put_nowait(line)
                except queue.Full:
                    # Keep the current record and propagate backpressure to the pipe.
                    guard.counters["backpressure"] += 1
                    guard.overload.set()
                    backlog.put(line)
        except Exception as exc:
            errors.append(exc)
        finally:
            backlog.put(None)

    threading.Thread(target=collect, daemon=True).start()
    check_at = time.monotonic() + 60
    while True:
        try:
            line = backlog.get(timeout=1)
        except queue.Empty:
            line = ""
        with guard.lock:
            if line is None:
                guard.flush()
                break
            if guard.unsaved and (not line or time.monotonic() - guard.last_flush >= 1):
                guard.flush()
            if guard.overload.is_set():
                guard.overload.clear()
                guard.stop(int(time.time()))
            if time.monotonic() >= check_at:
                check_at = time.monotonic() + 60
                guard.control({"actor": 1, "command": None})
                print(
                    json.dumps({"queue": backlog.qsize(), **guard.counters}),
                    file=sys.stderr,
                    flush=True,
                )
            if not line:
                continue
            try:
                guard.feed(json.loads(line), int(time.time()))
                guard.counters["processed"] += 1
            except (
                KeyError,
                AttributeError,
                TypeError,
                ValueError,
                RuntimeError,
                subprocess.SubprocessError,
            ):
                guard.counters["invalid"] += 1
                guard.stop(int(time.time()))
    if errors:
        raise errors[0]


def signature(stream, offset):
    tail = os.pread(stream.fileno(), min(256, offset), max(0, offset - 256))
    return hashlib.sha256(tail).hexdigest()


def segments(path, caddy):
    if caddy:
        pattern = (
            re.escape(path.stem)
            + r"-\d{4}-\d{2}-\d{2}T\d{2}-\d{2}-\d{2}\.\d{3}"
            + re.escape(path.suffix)
        )
        return sorted(
            f
            for f in path.parent.iterdir()
            if re.fullmatch(pattern, f.name) and not f.is_symlink() and f.is_file()
        )
    return [
        f
        for f in path.parent.glob(path.name + ".*")
        if f.name[len(path.name) + 1 :].isdigit() and not f.is_symlink() and f.is_file()
    ]


def follow(guard, path, *, once=False, caddy=False):
    """Follow append-only input. A rotation retains the old file as path.1, then .2 etc."""
    path = path.absolute()
    saved = guard.data.get("journal")
    if saved:
        guard.cursor = saved["cursor"]
        guard.pending = saved["pending"]
        guard.counters.update(saved["counters"])
        guard.last = saved["last"]
        if guard.cursor["source"] != [str(path), guard.host]:
            raise RuntimeError("Journal path or host changed")
    guard.recovering = True
    check_at = time.monotonic() + 60
    while True:
        if guard.cursor is None:
            source = path
        else:
            identity = guard.cursor["file"]
            source = None
            for candidate in [path, *segments(path, caddy)]:
                if candidate.is_symlink() or not candidate.is_file():
                    continue
                info = candidate.stat()
                if [info.st_dev, info.st_ino] == identity:
                    source = candidate
                    break
            if source is None:
                raise RuntimeError("Missing retained journal segment")
        with source.open("rb") as stream:
            info = os.fstat(stream.fileno())
            identity = [info.st_dev, info.st_ino]
            if guard.cursor is None:
                guard.cursor = dict(
                    source=[str(path), guard.host],
                    file=identity,
                    offset=0,
                    digest=signature(stream, 0),
                )
                guard.save()
            offset = guard.cursor["offset"]
            if (
                guard.cursor["file"] != identity
                or info.st_size < offset
                or signature(stream, offset) != guard.cursor["digest"]
            ):
                raise RuntimeError("Journal replaced or truncated")
            stream.seek(offset)
            while True:
                line = stream.readline(65537)
                if len(line) > 65536:
                    raise RuntimeError("Oversized journal record at saved cursor")
                with guard.lock:
                    if time.monotonic() >= check_at:
                        guard.control({"actor": 1, "command": None})
                        check_at = time.monotonic() + 60
                    if line.endswith(b"\n"):
                        now = int(time.time())
                        guard.in_record = True
                        guard.counters["received"] += 1
                        revision = guard.data["revision"]
                        try:
                            event = json.loads(line)
                            stamp = int(event["ts"])
                            if stamp < now - 30 and not guard.recovering:
                                guard.stop(now)
                                guard.recovering = True
                                guard.counters["stale"] += 1
                            if guard.recovering:
                                now = min(now, stamp)
                            guard.feed(event, now)
                            guard.counters["processed"] += 1
                        except (
                            KeyError,
                            AttributeError,
                            TypeError,
                            ValueError,
                            OverflowError,
                            RuntimeError,
                            subprocess.SubprocessError,
                        ):
                            guard.counters["invalid"] += 1
                            guard.stop(int(time.time()))
                        offset = stream.tell()
                        guard.cursor.update(
                            offset=offset, digest=signature(stream, offset)
                        )
                        guard.in_record = False
                        if guard.data["revision"] == revision:
                            guard.unsaved += 1
                        if (
                            guard.unsaved >= 256
                            or time.monotonic() - guard.last_flush >= 1
                            or guard.data["policy"]["mode"] == "enforce"
                            or guard.armed
                            and not (guard.recovering and guard.data.get("resume_host"))
                            and guard.data["revision"] != revision
                        ):
                            guard.flush()
                        continue
                    guard.flush()
                    if line:
                        stream.seek(offset)
                    current = path.stat()
                    if identity != [current.st_dev, current.st_ino]:
                        if line:
                            raise RuntimeError("Partial record in closed segment")
                        if os.fstat(stream.fileno()).st_size > offset:
                            continue
                        # Locate the current name again in case the producer rotated while reading.
                        archived = segments(path, caddy)
                        old = next(
                            (f for f in archived if os.path.samestat(f.stat(), info)),
                            None,
                        )
                        if old is None:
                            raise RuntimeError("Missing rotation segment")
                        if caddy:
                            successor = (archived + [path])[archived.index(old) + 1]
                        else:
                            number = int(old.name[len(path.name) + 1 :])
                            successor = (
                                path if number == 1 else Path(f"{path}.{number - 1}")
                            )
                        new = successor.stat()
                        guard.cursor.update(
                            file=[new.st_dev, new.st_ino],
                            offset=0,
                            digest=signature(stream, 0),
                        )
                        guard.save()
                        break
                    if not line and guard.recovering:
                        guard.finish_recovery()
                    if once:
                        return
                time.sleep(0.1)


if __name__ == "__main__":
    import fcntl

    parser = argparse.ArgumentParser()
    parser.add_argument("--host", required=True)
    source = parser.add_mutually_exclusive_group(required=True)
    source.add_argument("--log-file", type=Path)
    source.add_argument("--volatile-stdin", action="store_true")
    parser.add_argument("--allow", action="append", default=[])
    parser.add_argument("--verified-direct-peer", action="store_true")
    parser.add_argument("--permit-enforcement", action="store_true")
    parser.add_argument("--fail2ban-socket", type=Path)
    parser.add_argument("--caddy-rotation", action="store_true")
    args = parser.parse_args()
    if args.fail2ban_socket:
        SOCKET_ARGS = ("-s", str(args.fail2ban_socket))
    os.umask(0o077)
    lease = Path("/var/lib/remnashop-guard/reader.lock").open("a")
    fcntl.flock(lease, fcntl.LOCK_EX | fcntl.LOCK_NB)
    guard = Guard(
        args.host,
        Path("/var/lib/remnashop-guard/state.json"),
        args.permit_enforcement and args.verified_direct_peer,
        args.allow,
    )
    guard.recovering = args.log_file is not None
    if args.volatile_stdin and "journal" in guard.data:
        parser.error("Cannot discard a durable cursor")
    if args.volatile_stdin:
        guard.finish_recovery()
    sock = Path("/run/remnashop-guard/control.sock")
    if sock.is_socket():
        sock.unlink()
    with socketserver.UnixStreamServer(str(sock), Control) as server:
        server.guard = guard
        sock.chmod(0o660)
        threading.Thread(target=server.serve_forever, daemon=True).start()
        if args.log_file:
            follow(guard, args.log_file, caddy=args.caddy_rotation)
        else:
            run_stream(guard, sys.stdin)
