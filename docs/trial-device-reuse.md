# Shared devices on trials

A shared family tablet can link unrelated customers. Start with **Antifraud → Record only**.
Automatic enforcement is off by default. An administrator with ANTIFRAUD_SETTINGS_MANAGE
can select observation, a trial-only hold or a shop account block. No automatic action
deletes a subscription or puts contacts on the general blacklist. A shop account
block does not disconnect an existing tunnel.

## Evidence and review

Device events and inventory scans use the same SHA-256 fingerprints and PostgreSQL
history. The earliest trial ID identifies the prior subscription. A missing prior
subscription, an ambiguous timestamp or an old match requires review. The automatic
window runs from first observation of the earlier device through execution
(1–365 days, default 30). Changing the window, action or enabled state invalidates
older pending automatic work. Notification preferences are independent.

Manual inventory scans are observation only. Dismissing a shared-device case clears
the pending entry and suppresses repeat reports for that subscription. An account
exception covers future trials as well. Merging accounts transfers the device
observations while preserving incident attribution.

Before enforcement the worker checks the identities and trial again. A completed
non-test payment with a positive amount protects the account even before order
fulfilment. Changed or uncertain targets return to review. Legacy automatic
blacklist jobs for trial devices are ignored. Keep all workers on the same release.
