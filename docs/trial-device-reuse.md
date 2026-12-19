# Shared devices on trials

By default a repeated trial device generates a warning only. A shared tablet,
a restored backup or a spoofed HWID can give the same signal. Treat the
warning as a reason to review the account.

To enable automatic account blocking, review the blacklist subscription
action first. Set `APP_BLOCK_REUSED_TRIAL_DEVICE=true` in the shop environment
and recreate the processes that handle panel webhooks. This setting applies
to new observations only. No inventory scan runs.

* The first observed account is left alone. Each additional account must
  have a newer trial (higher subscription ID) than an observed one.
  Only device-added events count. Redis stores account IDs and subscription
  IDs under a SHA-256 digest of the HWID for a fixed 30 days. Removing the
  device does not erase the observation. Redis eviction resets the history.
* Only ordinary customers with a single non-deleted subscription that is
  still the active, unexpired trial qualify. Staff, review accounts and
  customers with paid subscription history are excluded from blocking.
* The account is blocked and the standard blacklist worker processes the
  configured subscription action. NONE leaves VPN access unchanged,
  DISABLE turns it off and DELETE deletes subscriptions. The worker reads
  the policy when it runs. No HWID, email or Telegram ID is added to a
  permanent blacklist by this check.
* To stop further automatic blocks, restore the flag to false and recreate
  the same processes. Review previously blocked accounts manually. Unblocking
  an account does not restore disabled or deleted subscriptions.
