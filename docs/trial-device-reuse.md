# Shared devices on trials

By default a qualifying match goes to **HWID matches -> Pending** without blocking access. A shared tablet,
a restored backup or a spoofed HWID can give the same signal. Treat the
warning as a reason to review the account.

After migrating and updating all workers, open **Blacklist** in the dashboard.
For automatic blocking only, choose the trial action and enable **Block repeat trials by HWID**.
This requires the blacklist settings update permission. The switch defaults to
off and the trial action defaults to NONE, independent of the regular blacklist.
No restart or inventory scan is needed. Only new matches trigger a block.

* The first observed account is left alone. Each additional account must
  have a newer trial (higher subscription ID) than an observed one.
  Only device-added events count. Redis stores account IDs and subscription
  IDs under a SHA-256 digest of the HWID for a fixed 30 days. Removing the
  device does not erase the observation. Redis eviction resets only the automatic enforcement window.
* Only ordinary customers with a single non-deleted subscription that is
  still the active, unexpired trial qualify. Staff, review accounts and
  customers with paid subscription history are excluded from blocking.
* PAUSE keeps the account open and the match pending. It places an indefinite
  administrative hold on the trial. Review the linked accounts, then lift the
  hold from the subscription card. Adding an exception alone never removes a
  hold. Other suspension reasons remain independent. Manual pause requires
  TRIAL_DEVICES_VIEW, TRIAL_DEVICES_BLOCK and SUBSCRIPTIONS_HOLD_PLACE.
* NONE, DISABLE and DELETE block the account. NONE leaves VPN access unchanged.
  DISABLE adds the native blacklist restriction, lifted on unblock. DELETE
  permanently revokes only the matching trial. No permanent HWID ban is added.
* Turning automation off stops new automatic actions. Existing holds and
  blocks still require review.

## History after trial deletion

Migration 1086 creates a shop-side record for each device and account observed
by a trial device-added webhook or a completed inventory scan. Even the first
binding is saved. The record contains a SHA-256 digest of the HWID, shop account
ID, original trial ID and first observation time. Treat digests as pseudonymous
data. The review API never returns them.

Deleting the subscription or removing the device does not remove the record.
A later match found only in this history is sent to Pending, even with automatic
blocking enabled. Removing an account or anonymizing it clears its device history.
Exempt accounts are excluded. History has no separate time limit while the account
exists. Rolling back 1086 discards these records.

Run the inventory scan after upgrading to seed current bindings. Removed devices
that the shop never observed cannot be recovered. The dashboard marks peers with
a deleted trial. Their profiles remain available while the account exists.

## Checking existing devices

Choose **Check existing devices** under Blacklist / HWID matches. This requires
TRIAL_DEVICES_VIEW, TRIAL_DEVICES_SCAN and SUBSCRIPTIONS_DEVICES_VIEW. The dashboard waits for
the scan, switches to Pending and reports device bindings, matching groups,
new accounts and expanded reviews. You can run it again safely.

The scanner reads all pages before writing. It groups nonblank device IDs
in memory, maps them to distinct shop accounts on non-deleted trials
(including expired trials), merges retained observations and queues later current trials with their peers.
The earliest trial in each group is evidence only. Existing pending entries
are merged, and blocks and exemptions are preserved. An expired trial may
appear as evidence but cannot be blocked via the active-trial action.

This path never calls webhook enforcement or writes the Redis detection
window. Even with automatic deletion enabled it changes only review metadata.
Offset pagination reads a live inventory. A changed total, a duplicate binding
or an incomplete page sequence aborts the pass. Concurrent replacements that
keep the total stable can still require a second pass.

## Reviewing blocks

Under Blacklist, open **HWID matches**. Pending shows new eligible matches
observed while automatic blocking was off. Use the manual scan below for existing devices.
Inspect the linked profiles before deciding. Add exception skips this account
without blocking it. Block account targets only the selected customer and
requires TRIAL_DEVICES_VIEW, TRIAL_DEVICES_BLOCK and USERS_BLOCK. The dialog defaults to keeping VPN access. Disabling
or deleting also requires SUBSCRIPTIONS_STATUS_MANAGE or SUBSCRIPTIONS_DELETE,
respectively. The worker uses the confirmed choice even if automation is off.
The server rechecks the selected trial before accepting the decision.
Turning automatic blocking on does not process the pending backlog.

 Search by account ID, Telegram ID, name,
username or email. The Blocked tab lists current HWID blocks with the
subscription ID responsible. It does not infer past blocks from an IP or HWID.
Use Add exception to clear that HWID block for this account and skip
future trial device checks. Manual and source-list matches still block access.
This does not grant another trial or restore a disabled or deleted subscription.

Under Exceptions, Resume checks removes the exemption without blocking anyone
immediately. Checks apply to newly observed matches. Existing Redis history
is not reset. Read access requires TRIAL_DEVICES_VIEW. Exception changes also
require TRIAL_DEVICES_EXCEPTION, USERS_UNBLOCK and BLACKLIST_SETTINGS_UPDATE.

Account merges retain the earliest observation and its trial ID for each device.
When timestamps match, the destination account’s record wins.

This revision extends the unreleased migration 1085. Testers of the earlier
PR snapshot should use a fresh test database. Downgrading loses the policy,
block provenance and exceptions, without undoing existing account blocks.


Each match records the other shop account IDs observed on that device at
detection time, without persisting the HWID in the review list. Names are
resolved at read time. Deleted, staff and review accounts are omitted.
This snapshot survives Redis expiry and remains visible on the Exceptions
tab until checks resume. A manual scan can add peers to a pending record. With user detail
permission, select any name to open its dashboard profile in place.

## Antifraud incident journal

The journal integrates ideas and code from [efinskiy’s PR #311](https://github.com/remnashop/remnashop/pull/311)
at d9f572bc. The original commits are included in the merge. Migration 1087 follows
the device policy and history migrations. Enable incident detection under Antifraud.
Security alerts, incident evidence, review notes and the background inventory scan
are available there. The customer notification switch applies to journal penalties.
Retryable panel failures wait one minute and then five minutes before returning
to manual review after the final failure.

Manual scans collect evidence only. When automatic handling in Blacklist is enabled,
it takes precedence over automatic journal enforcement. Use Blacklist for exceptions,
trial-only holds, and the separate disable/delete options. A journal account block
uses the standard identity blacklist. Dismissing a report does not exempt the account.
