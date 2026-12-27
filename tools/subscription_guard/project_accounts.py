"""Join two private, read-only extracts without sending request URLs to the guard."""

import ipaddress
import json
import os
import sys
import tempfile
import time
from pathlib import Path


def project(owners, observations, now):
    users = {}
    for row in owners:
        panel = row["panel_id"]
        users[panel] = None if panel in users else (row["user_id"], row["status"])
    groups = {}
    for row in observations:
        user = users.get(row["panel_id"])
        if not user or not now - 8 * 86400 <= row["seen"] <= now:
            continue
        ip = str(ipaddress.ip_address(row["ip"]))
        peers = groups.setdefault(ip, {})
        uid, status = user
        if uid not in peers or row["seen"] > peers[uid]["seen"]:
            peers[uid] = dict(user_id=uid, status=status, seen=row["seen"])
    return dict(
        at=now, by_ip={ip: list(group.values()) for ip, group in groups.items()}
    )


if __name__ == "__main__":
    os.umask(0o077)
    target = Path("/var/lib/remnashop-guard/accounts.json")
    payload = json.load(sys.stdin)
    now = int(time.time())
    if not now - 120 <= payload["at"] <= now:
        raise ValueError("Stale extract")
    raw = json.dumps(
        project(payload["owners"], payload["observations"], payload["at"])
    ).encode()
    if len(raw) > 4194304:
        raise ValueError("Restrict extract to active IPs")
    with tempfile.NamedTemporaryFile(dir=target.parent, delete=False) as stream:
        stream.write(raw)
    os.replace(stream.name, target)
