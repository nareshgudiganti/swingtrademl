# The support file

A small, safe summary of how the server is doing, for a helper (a person or an AI agent) who has no access to
production. Rules approved by the owner on 26 Dec 2026 (IST). Task V2-M08-T09, issue #376.

| Question | Rule |
|---|---|
| Who can read it on the server | The owner only (`GET /api/v1/ops/support-bundle`). A service key is refused. |
| How it is collected | The owner opens it and saves the answer by hand. No script, schedule or automatic sending. |
| Format | The JSON answer, unchanged. |
| Who may be given a copy | The owner, and helpers the owner names each time. |
| How long a copy is kept | 30 days, then the owner deletes it. Nothing deletes it automatically. |

**In the file:** the deployed version; whether the worker, database and data are fine; jobs that need a look; how
full the disk is, as a range; the active models' names and versions; the last model backup; error counts by kind.

**Never in the file:** passwords, keys, settings, people, e-mail addresses, holdings, orders, prices, profit or loss,
addresses of servers, folder names, exact disk sizes, or log lines.

A check that cannot be read says "unavailable", never "ok". The code is `services/support_bundle.py`.
