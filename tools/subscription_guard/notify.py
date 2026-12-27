"""Optional, separate Telegram digest for local guard events."""

import collections
import json
import os
import sys
import threading
import urllib.request


def send(counts, token, chat):
    summary = ", ".join(f"{reason}: {n}" for reason, n in counts.items())
    data = json.dumps({"chat_id": chat, "text": "Fail2ban · " + summary}).encode()
    request = urllib.request.Request(
        "https://api.telegram.org/bot" + token + "/sendMessage",
        data=data,
        headers={"Content-Type": "application/json"},
    )
    with urllib.request.urlopen(request, timeout=5) as reply:
        if not json.load(reply)["ok"]:
            raise ValueError


def main():
    token = os.environ.get("GUARD_BOT_TOKEN")
    chat = os.environ.get("GUARD_CHAT_ID")
    counts = collections.Counter()
    lock = threading.Lock()
    stop = threading.Event()

    def digest():
        while True:
            done = stop.wait(60)
            with lock:
                batch = counts.copy()
                counts.clear()
            if batch:
                try:
                    send(batch, token, chat)
                except (OSError, ValueError):
                    print("Guard digest delivery failed", file=sys.stderr)
            if done:
                return

    if token and chat:
        threading.Thread(target=digest).start()
    try:
        for line in sys.stdin:
            print(line, end="", file=sys.stderr)
            try:
                row = json.loads(line)
                if row["simulated"] is False and row["reason"] in (
                    "python",
                    "scanner",
                    "release",
                    "failure",
                ):
                    with lock:
                        counts[row["reason"]] += 1
            except (KeyError, ValueError, TypeError):
                continue
    finally:
        stop.set()


if __name__ == "__main__":
    main()
