# E6 production role check (#426, #414)

What this is: one script that asks the server, with GET requests only, who can read what. It is the
"production role check" half of release item E6. The other half (reviewing the access log) is separate.

Script: `backend/scripts/e6_role_check.py` (standard library only; nothing to install).
Nobody has run it against production yet. It was proved only against a local server with made-up people
(see "What the local proof showed" at the end).

## What it does and does not do

- It sends **GET requests only**. It never logs in, never writes, never calls Zerodha. Routes that pass
  through to Zerodha (for example `/portfolio/holdings`, `/portfolio/real/account`) are left out on purpose.
- It asks 22 routes four times each, once per identity: owner, tester, member, and nobody signed in.
- Owner-only routes (admin, ops, safety, alerts, brain go-live, personal finance, mutual funds, real-account
  report, research and paper observatory): the owner must get 200, tester and member 403, nobody 401.
- Plan-controlled routes (the brain's run and health pages): the owner gets 200, a free-plan member 403,
  nobody 401. A tester gets 200 while plans are switched off and 403 once plans are on, so you tell the
  script which it is (`E6_PLANS_ENABLED`).
- It prints a pass/fail table. It never prints a token, a key, a response body or a header.

## What you need

Four things, all set as environment variables in your own terminal (names only here; the values are yours):

| Name | What to put in it |
|---|---|
| `E6_BASE_URL` | The site address, **https only**, no slash and no `/api/v1`: `https://swingtrademl.com` |
| `E6_OWNER_TOKEN` | Your own signed-in token. Alternative: `E6_OWNER_API_KEY` (the shared API key) |
| `E6_TESTER_TOKEN` | A signed-in tester account's token |
| `E6_MEMBER_TOKEN` | A signed-in **free-plan** member account's token |
| `E6_PLANS_ENABLED` | `yes` or `no`: whether the plans switch is on (Admin > Plans). Optional, see below |

Where a token comes from: sign in to the site in a browser as that person, open the browser's developer
tools, Application tab, Local Storage, key `stml.token`, and copy the value. Do the same for the tester and
the member (use two separate browser profiles or sign out between them). You do not need to paste a token
into any file. Do not read `.env`; nothing here needs it.

Use real test accounts, not real customers. If you have no tester or member account yet, create them from
Admin > Users (an invited tester, and a member on the Free plan), and delete them afterwards if you wish.

If you leave `E6_PLANS_ENABLED` out, the plan-controlled tester rows are shown as INFO (not judged) and the
run still reports PASS when everything else passes.

## Run it

Use `https://` for the real site. The script refuses plain `http://` to any host except `localhost` or
`127.0.0.1`, before sending anything, so a token can never travel unencrypted.

In a terminal at the repository root (PowerShell shown; Git Bash uses `export NAME=value`):

```powershell
$env:E6_BASE_URL      = "https://swingtrademl.com"
$env:E6_OWNER_TOKEN   = "<paste owner token>"
$env:E6_TESTER_TOKEN  = "<paste tester token>"
$env:E6_MEMBER_TOKEN  = "<paste member token>"
$env:E6_PLANS_ENABLED = "no"        # or "yes"
python backend/scripts/e6_role_check.py
```

Then clear the variables (`Remove-Item Env:E6_*`) or close the terminal.

It makes about 88 requests with a short pause between them. Expect 2 to 5 minutes. The server is not put
under load, and nothing it reads changes.

## What good looks like

Every line says PASS and the last line is `RESULT: PASS`. The first lines look like this:

```
E6 role check against https://swingtrademl.com (GET only).
Roles without a credential: none.
route                          role      expect got       result
/admin/modules                 owner     200    200       PASS
/admin/modules                 tester    403    403       PASS
/admin/modules                 member    403    403       PASS
/admin/modules                 anonymous 401    401       PASS
...
Summary: 88 pass, 0 fail, 0 info, 0 skipped.
RESULT: PASS.
```

Exit codes: 0 pass, 1 at least one FAIL, 2 a credential was missing (incomplete, not a pass).

## If something fails

- **FAIL where a tester, member or anonymous got 200**: a real access leak. Stop, do not sign off E6, and
  send the table (it holds no secrets) to the Feature Manager. Do not paste the tokens.
- **FAIL where the owner got 404**: that module is switched off in production (Admin > Modules). Switch it
  on or take the row out of the sign-off, with a note.
- **FAIL where the owner got 401**: the owner token has expired. Sign in again and copy a fresh one.
- **`no-answer`**: the site could not be reached. Check the address and your connection.
- **FAIL on a tester row while `E6_PLANS_ENABLED` is wrong**: run again with the correct value.

## Notes for reviewers

- The route list is in the script (`ROUTES`). `backend/tests/test_e6_role_check.py` checks that each one is
  a real GET route in the API contract, that the script can only send GET, that the output never contains a
  credential, and that a missing role is "incomplete", never a pass.
- The expected answers come from `api/deps.py` (`require_auth`, `TESTER_PRIVATE_PREFIXES`) and the router
  guards; if those change on purpose, update the script and this note together.

## What the local proof showed

Run against a throwaway local server (own database, made-up owner, tester and member, made-up keys; no
production, no real account), 10 Dec 2026:

| Plans switch | Result |
|---|---|
| off (`E6_PLANS_ENABLED=no`) | 88 pass, 0 fail, `RESULT: PASS`, about 3 minutes on a slow local machine |
| on (`E6_PLANS_ENABLED=yes`) | 88 pass, 0 fail, `RESULT: PASS` |
| left out | 86 pass, 0 fail, 2 INFO (the two tester rows that depend on the switch), `RESULT: PASS` |

The first local tries failed for good reasons and were fixed before this PR: the brain module was switched
off on that local server (owner got 404), two routes needed query parameters (owner got 422) and three
research and paper-observatory routes are owner-only by design (a tester gets 403 whatever the plans switch
says). A failing owner row therefore means "look at this route", not necessarily "a leak".
