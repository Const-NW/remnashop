# Optional network observations

Requires the antifraud dashboard and permissions from #453. No database migration.
The dashboard hides the section unless a feed directory is present. Only users with
both ANTIFRAUD_VIEW and ANTIFRAUD_DETAIL_VIEW can read the report. ANTIFRAUD_REVIEW
is additionally required to acknowledge a current event. The first acknowledgement
stores a reviewer ID in Redis for up to 30 days. This shared marker is temporary,
not an audit log. No account, link, firewall or block list is modified.

## Producer contract

Mount a dedicated directory read-only at /run/remnashop-antifraud in the Linux API
container. Never mount the journal, signing keys or request logs. Use a trusted
external producer and atomically replace network.json in that directory every
minute. Keep it readable only by the producer and API group. Remove the mount to
disable. No producer or scheduled job is installed by this change.

See NetworkSnapshot in OpenAPI for the exact schema and accepted codes.
Example with illustrative Unix seconds and opaque identifiers

```json
{"version":1,"now":1800000000,"last_ok":1799999999,"snapshot":1799999900,"gaps":0,
"truncated":false,"totals":[{"kind":"probe","today":3,"yesterday":0}],
"items":[{"id":"aaaaaaaaaaaaaaaaaaaaaaaa","src":"bbbbbbbbbbbbbbbb","ts":1799999988,
"kind":"probe","hits":3,"reason":"cms","historical":0,"protected":0}]}
```

Use stable keyed pseudonyms per event and source. Never send IPs, tokens, URLs or
user identifiers. Count requests over rolling 24-hour windows. Supply newest cases
first, up to 1000 from the past 30 days, setting truncated if more exist.
Missing or invalid files, symlinks and inputs over 512 KiB are unavailable.
Gaps, collection lag over 180 seconds or a reference snapshot over 30 minutes old
disable review and show a warning. A Python user agent alone proves no abuse.
