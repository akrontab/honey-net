# Querying Loki

How to find, filter and count what the honeypots ship to Loki.

## Where to look

Both endpoints listen on the log-stack Tailscale IP only (see `state.json`), so join the tailnet first.

| What            | Where                                                          |
| --------------- | -------------------------------------------------------------- |
| Grafana Explore | `http://<log-stack-ts-ip>:3000/explore`                        |
| Loki HTTP API   | `http://<log-stack-ts-ip>:3100`                                |
| Retention       | 720h (30 days), set in `log-stack/deploy/loki/loki-config.yml` |

To check which streams are flowing right now, run `python honey.py check-logs --by-host`.

## What's in Loki

Every line has these indexed **labels**: `job`, `host`, `service_name`, and `honeypot` (on `events` only). Everything else (`src_ip`, `username`, `event_type`, ...) is inside the JSON line. Parse it with `| json` before you can filter or group on it.

| Stream                            | Holds                                                                                                    | Use for                   |
| --------------------------------- | -------------------------------------------------------------------------------------------------------- | ------------------------- |
| `{job="events"}`                  | Normalized events from every honeypot: `connect`, `login`, `command`, `query`, `download`, `session_end` | Anything across honeypots |
| `{job="cowrie"}`                  | Raw Cowrie SSH/Telnet events (`eventid`, client version, ...)                                            | SSH forensics             |
| `{job="mysql"}`                   | Raw MySQL honeypot events                                                                                | Query-level detail        |
| `{job="http"}`                    | Raw HTTP honeypot events                                                                                 | Web scanning              |
| `{job=~"smb\|ftp"}`               | Raw SMB and FTP events                                                                                   | File-share probes         |
| `{job="auth"}` / `{job="syslog"}` | Host `auth.log` and syslog from every server                                                             | Host security             |
| `{job="detections"}`              | Alerting detector output                                                                                 | Triage                    |
| `{job="malware"}`                 | Malware catalog events                                                                                   | Sample pipeline           |

The normalized schema (core fields and `meta` keys) is defined in `honey-pots/CLAUDE.md`.

## How a query reads

LogQL runs left to right:

```
{job="events", honeypot="cowrie"}   # 1. select streams by label (fast)
  |= "wget"                         # 2. plain-text line filter (cheap, before parsing)
  | json                            # 3. parse JSON; meta.x becomes meta_x
  | event_type="command"            # 4. filter on parsed fields
```

Wrap it in `count_over_time(... [1h])` and `sum by (field)` to turn lines into numbers.

## Grafana Explore

1. Open Explore and pick the **Loki** data source.
2. Switch the editor from **Builder** to **Code** and paste a query from below.
3. Set the time range (top right). Start with the last hour.
4. Log queries show lines: expand one to see its parsed fields, and click the magnifier next to a field to filter on it.
5. Metric queries show a graph. Switch to **Table** for top-N lists.
6. Use **Split** to put the normalized and raw streams side by side for one session.

## Cookbook

Queries marked ✓ were checked against the live server on 2026-11-19.

**Everything from one honeypot** ✓
```
{job="events", honeypot="cowrie"} | json
```

**Event volume by type** ✓
```
sum by (event_type) (count_over_time({job="events"} | json [24h]))
```

**Top attacking IPs** ✓
```
topk(10, sum by (src_ip) (count_over_time({job="events"} | json [24h])))
```

**Login success vs failure** ✓
```
sum by (meta_login_success) (count_over_time({job="events"} | json | event_type="login" [24h]))
```

**Most-tried usernames** ✓ (1h window)
```
topk(10, sum by (username) (count_over_time({job="events"} | json | event_type="login" [1h])))
```
Grouping by `username, password` over 24h hits Loki's 500-series limit. Keep the window short or filter first.

**Everything one attacker did**
```
{job="events"} | json | src_ip="1.2.3.4"
  | line_format "{{.event_type}}  {{.honeypot}}  {{.username}}  {{.payload}}"
```

**Replay one session**
```
{job="events"} | json | session_id="7dfc13f21e57"
```

**Commands that fetch something**
```
{job="events", honeypot="cowrie"} |~ "wget|curl|tftp" | json | event_type="command"
```

**Malware download URLs**
```
{job="events"} | json | event_type="download"
  | line_format "{{.src_ip}}  {{.meta_url}}  {{.sample_sha256}}"
```

**MySQL queries attackers ran**
```
{job="events", honeypot="mysql"} | json | event_type="query" | line_format "{{.src_ip}}  {{.payload}}"
```

**Raw Cowrie detail for an IP** (keeps fields the normalized stream drops)
```
{job="cowrie"} | json | src_ip="1.2.3.4"
```

## From the terminal

The HTTP API takes the same LogQL. From PowerShell, use `curl.exe` or Git Bash.

```bash
LOKI=http://<log-stack-ts-ip>:3100

# List label values
curl -s $LOKI/loki/api/v1/label/job/values

# Raw lines (limit caps at 5000; page by moving start/end for more)  ✓
curl -s -G $LOKI/loki/api/v1/query_range \
  --data-urlencode 'query={job="events"} | json | event_type="login"' \
  --data-urlencode since=1h --data-urlencode limit=1000

# A count right now  ✓
curl -s -G $LOKI/loki/api/v1/query \
  --data-urlencode 'query=topk(10, sum by (src_ip) (count_over_time({job="events"} | json [24h])))'
```

For the original files rather than Loki's copy, `python honey.py logs --server <name>` pulls the NDJSON logs straight from a honeypot.

## Gotchas

- **Labels and fields are different.** `{event_type="login"}` matches nothing because `event_type` isn't a label. Write `| json | event_type="login"`.
- **Nested keys are flattened.** `meta.login_success` becomes `meta_login_success`, and its value is the string `"true"`, not a boolean.
- **Every query needs a label selector.** `{job=~".+"}` works but scans everything. Name the job.
- **Series limit.** `sum by (...)` on high-cardinality fields (passwords, IPs) over long windows fails with "maximum of series (500) reached". Shorten the window or filter first.
- **Raw and normalized streams duplicate each other.** Count from `{job="events"}` or from the raw job, never both.
- **Dashboard variables filter silently.** Many panels use `host=~"$host"`. A server that isn't shipping never shows up in the dropdown, so its panels show "No data". Run `check-logs` before debugging a dashboard.
