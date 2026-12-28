# Optional subscription guard

No installation or activation on upgrade. The dashboard checks the local agent on demand.
This is separate from the pseudonymous network snapshot. The guard processes fresh
Caddy **access** logs for exactly one subscription hostname, including successful requests.
Use only on a directly connected listener with the real peer in remote_ip. Behind a CDN or
proxy this could deny an entire relay. Never trust a client-supplied forwarding header.
A User-Agent containing python (case insensitive) triggers immediately, regardless of status.
This is a policy signal, not proof of intent. The first request has already completed.
For scans only, count distinct suspicious paths on 403/404/502 with two categories or
a secrets probe. Default threshold is five in 120 seconds. Select one to act on the first
recognized probe (environment files, repository metadata, configuration, WordPress,
PHP or administrative paths). Trusted access logs may mark a probe before URI
redaction using a server-generated top-level sg_probe field equal to "yes".
Never derive that field from a client header. Configure three nondecreasing
durations of 1–43200 minutes, e.g. 1440, 10080 and 43200 for 1/7/30 days.
Ensure the proxy can read the denial markers, and test this with the service umask. Never enforce historical backlog.

## Integration on a dedicated host

1. Create a private state directory /var/lib/remnashop-guard and a dedicated
   /run/remnashop-guard directory owned by the agent with the dashboard's private
   group and setgid mode 2750. Bind only the socket directory read-only into the API
   at the same path, grant its process the private group. This group is privileged.
   Do not expose the Fail2ban socket, host filesystem, Docker socket or SSH to the API.
2. Start python3 guard.py --host sub.example.org --log-file /private/access.jsonl
   under a restart supervisor. Use a dedicated, persistent, append-only JSON log
   with a newline per event, readable by the agent. Add --allow IP for permanent exclusions. State is private, holds at most
   1000 actions including IPs, and tracks repeat tiers separately for 30 days since the last strike (up to 10000 entries).
   Restrict and rotate stderr logs. Protect any personal data. Do not share access logs.
3. Verify simulation in Antifraud. Raw IPs require a human session with detail, view, settings read and management access.
   Writes additionally require settings management and enforcement. A stale revision
   requires refresh. The default durations are 60, 1440 and 10080 minutes.
4. For an explicitly authorized installation only, place remnashop-only.conf in
   /etc/fail2ban/action.d and remnashop-subscriptions.local in /etc/fail2ban/jail.d.
   Create an empty root-owned /var/lib/remnashop-guard/empty.log. Validate Fail2ban
   configuration. Reserve all three jails exclusively for the agent.
   Fail2ban 1.0.2 shares manual ban duration within a jail. Each tier has its own jail.
   Duration changes require that tier to be empty. For custom times also update the
   corresponding host config before restarting Fail2ban to preserve restore defaults. No firewall or SSH action.
   The agent needs fail2ban-client access only on the host in enforcement-capable mode.
   Make /run/remnashop-denied visible read-only to Caddy. Add the following matcher
   and response inside the subscription site only, before proxying, and validate Caddy.

```caddyfile
@denied file {
    root /run/remnashop-denied
    try_files /{remote_host}
}
respond @denied 403
```

5. Verify marker creation, expiration, proxy response and removal on a test host.
   The dashboard shows jail membership, not proof of the response at the proxy.
   Only after approval start with --verified-direct-peer --permit-enforcement and separately confirm in
   the dashboard. On restart the saved mode resumes only for the same host with both flags,
   after journal catch-up and a successful check of jail actions, markers and
   occupied tier durations. Recovery never bans from the backlog. An operator
   switching to observation during recovery cancels resumption. A safety stop
   stays in observation until explicitly enabled again. Use --fail2ban-socket
   for a dedicated local instance. Previous bans remain until
   expiry or manual release. Adding an exception does not remove an existing ban.
   Emergency rollback: remove the site matcher, validate and reload the proxy,
   stop the agent and retire only these three jails. Check for stale markers before reuse.

Optional alerts: pipe the agent's stderr separately into notify.py with
GUARD_BOT_TOKEN and GUARD_CHAT_ID set in the notifier environment only. It sends
only event type and counts for real actions, never IPs, credentials or request paths.
Leave unset to disable. No messages are sent by the web application.

Run python3 -m unittest discover tools/subscription_guard. No live jail required.

Create /run/remnashop-denied with mode 0755 before arming. Every minute and on
dashboard reads, compare jail membership and markers. Unknown markers stop
enforcement. Only previously recorded addresses missing on two checks are
eligible for marker cleanup. A marker alone cannot prove HTTP routing.
A diverging client_ip or backlog overflow switches back to simulation.
Check stderr counters and monitor the supervisor separately for input EOF.

Optional associations: supply project_accounts.py with a fresh private JSON object
on stdin using a trusted local read-only export every minute. Include at (epoch
seconds), owners (panel_id, user_id, status for ordinary users), observations
(panel_id, ip, seen in epoch seconds). Use matching numeric panel IDs, exclude
privileged accounts and omit URLs. Data is private to the agent. Snapshots older
than five minutes, ambiguous owners and groups above 25 are omitted. Associations
show the last request within a day of an active ban and never authorize action.

### Durable input and crash recovery

Use --log-file for recovery. On first start the current file is read from byte zero.
Keep the source and state on persistent volumes. Only one agent may own the state.
State, pending scanner evidence, counters and the offset of the next unread byte
are checkpointed together by fsync, atomic rename and directory fsync. Incomplete
lines wait for a newline. An interrupted batch is re-read from the last checkpoint
in observation mode. No ban is replayed on restart. The change does not make
external actions, alerts or stderr exactly-once. Keep both access and state files
private. Existing simulation and incident retention limits still apply.

By default use non-truncating numbered rotation (access.jsonl.1 is newest, .2 next).
Finish writing the previous segment before starting its successor. Retain all
unconsumed segments uncompressed. For timestamp-based Caddy rotation pass --caddy-rotation with uncompressed UTC archives named access-YYYY-MM-DDTHH-MM-SS.sss.jsonl in chronological order. Copytruncate
and deleting unread files are unsupported. On a missing segment, cursor mismatch
or oversized record the agent stops instead of silently skipping ahead. Restore
the original file before restart. Source loss before durable append, disk failure
and an exhausted retention window are outside the recovery guarantee.

### Legacy pipe input (--volatile-stdin, no restart recovery)

Existing stdin deployments must explicitly choose --volatile-stdin or migrate
to --log-file. Never feed live events from both sources into the same state.


The 2048-line queue blocks the reader when full. Each wait increments
backpressure, not dropped. Use a pipe or another producer that can wait.
The agent switches to observation under pressure. Only input lines over 65536
characters count as dropped. Malformed and stale events have separate counters.
The 30-second freshness check still prevents delayed enforcement.
Simulation emits each decision immediately and checkpoints state every 256
decisions, after roughly a second or on clean EOF. Policy changes, releases
and live bans are saved immediately. An abrupt process loss can lose queued
input and the unflushed simulation batch. Keep source logs for offline analysis.
