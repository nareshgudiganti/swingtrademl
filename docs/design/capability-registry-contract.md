# Capability registry: API contract (#335)

Status: **contract for parallel work** (backend DEV-01, admin screen DEV-04), 8 Dec 2026. Built on ADR-003 and
target architecture §7. The migration in this design **needs the owner's approval before merge**. Payments stay off.

This page fixes the names and shapes that both sides build against. Anything not written here is an implementation
detail and may change.

## 1. What a capability is

One registry, in `backend/src/swing_trade_ml/core/capabilities.py`. Each entry:

| Field | Type | Meaning |
|---|---|---|
| `id` | string, stable | Never renamed once shipped. Lower-case `area.thing`. |
| `label`, `description`, `group` | string | Plain English, shown in Admin. |
| `module` | string or null | The module (core/modules.py) it belongs to. |
| `kind` | `"plan"` or `"switch"` | `plan`: who may use it depends on the plan. `switch`: one global on/off for everyone. |
| `default` | bool | The code default (layer 1). |
| `env_var` | string or null | The environment value that replaces the default when set (layer 2). |
| `protected` | bool | Shown in Admin, never changeable there. |
| `plans` | object, `kind=plan` only | Default grant per plan: `{"free": bool, "pro": bool}`. |
| `legacy_feature` | string or null | The old `core/plans.py` FEATURES key. Kept so stored plans keep working. |
| `routes` | list | The API routes it opens for plan callers (formerly `ROUTE_RULES` and `brain_route_access`). |

**Protected and never registered as editable:** risk limits, sizing, stops and exits, order placement, the
paper-mode guards, `TRADING_MODE`, `ALLOW_LIVE_TRADING`, the trial freeze and frozen protocol constants. They stay
in code and tests (`review-risk`). The two release switches that touch orders or models are registered as
`protected` and read-only, so Admin shows them but cannot change them.

## 2. Capability IDs (v1)

Plan capabilities (migrated from `core/plans.py` FEATURES; defaults equal today's `DEFAULT_PLANS`):

| id | legacy_feature | Free | Pro | Routes opened for plan callers |
|---|---|---|---|---|
| `picks.view` | `picks` | yes | yes | GET /signals/picks |
| `picks.all_models` | `all_models` | no | yes | (filter inside the picks routes) |
| `picks.sizing` | `sizing` | no | yes | GET /signals/top-picks |
| `market.regime` | `regime` | yes | yes | GET /market-data/regime |
| `results.track_record` | `track_record` | yes | yes | GET /signals/track-record |
| `results.bot_trades` | `bot_performance` | no | yes | GET /portfolio/trades?book=bot |
| `results.bot_positions` | `bot_portfolio` | no | yes | GET /portfolio/positions/detailed?book=bot, GET /portfolio/summary?book=bot, GET /signals/buy-list |
| `models.lab` | `model_lab` | no | yes | GET /ml/models, GET /ml/calibration |
| `screens.digest` | `screen_digest` | no | yes | GET /me/screens/{screen_id}/digest, GET /me/watchlist/digest |
| `trademind.view` | `trademind` | no | yes | the Brain consumer GET routes (today's `brain_route_access` "trademind" set) |

Switch capabilities (migrated from `core/release_switches.py`):

| id | env_var | default | protected | Admin can |
|---|---|---|---|---|
| `account.open_signup` | `ALLOW_SIGNUP` | off | no | switch it off (only narrow) |
| `app.customer_screens` | `ALLOW_CUSTOMER_SCREENS` | off | no | nothing: **override not supported**, set on the server only (its guard reads the deployment layer, so an Admin 'off' would do nothing). `PUT .../override` answers 409 "is set on the server, not in Admin"; the list entry has `"override_supported": false` |
| `models.promotion` | `ALLOW_MODEL_PROMOTION` | off | **yes** | nothing (read-only) |
| `orders.real_holdings` | `ALLOW_REAL_HOLDINGS_ORDERS` | off | **yes** | nothing (read-only) |

New capabilities are added to this list by a code change. An id is never reused for a different meaning.

## 3. Resolution order

For one caller and one capability:

1. **Code default** (`default`).
2. **Environment** (`env_var`, when set) replaces the default. Layers 1 and 2 together are the *deployment layer*.
3. **Admin override** (`capability_overrides`): `off` switches it off for everyone; no row means inherit.
4. **Plan** (`kind=plan` only): the plan's grant. Source, first found: a `plan_capabilities` row, then the plan's
   stored `subscription_plans.features[legacy_feature]` (today's Plans Manager data), then the registry default.
5. **Role**: the owner and a tester while plans are off are *unrestricted*, which skips layer 4 only. Members always
   get layer 4. A scoped service key is judged by its scope, as today.

Rules:
- **From layer 2 on, a denial is final.** Allowed = deployment allows it AND no later layer denies it. An override,
  plan or role never turns on what the deployment layer has off.
- **Protected** capabilities ignore layers 3 and 4 entirely. Admin writes to them are refused (409).
- Unlisted routes stay **owner-only**, exactly as today.
- **Zero behaviour change at deploy:** both new tables start empty, so every answer equals today's.
- A change takes effect without a deploy, at once in every process: the two small tables are read on each request
  with the request's own database session (no cache).

`reason` codes, first denying layer: `deployment_off`, `admin_off`, `not_in_plan`. `null` when allowed.

## 4. `GET /api/v1/me/capabilities`

Any signed-in person or the API key. Read-only. The frontend hides things with it; the backend enforces anyway.
Honours `X-Preview-Plan` for the owner, like `/me/plan`.

```json
{
  "plan": "free",
  "unrestricted": false,
  "previewing": false,
  "capabilities": {
    "picks.view":        {"allowed": true,  "reason": null},
    "picks.sizing":      {"allowed": false, "reason": "not_in_plan"},
    "trademind.view":    {"allowed": false, "reason": "not_in_plan"},
    "account.open_signup": {"allowed": false, "reason": "deployment_off"}
  }
}
```

- `plan` is null for unrestricted callers (owner, tester while plans are off).
- Every registered id is present.
- Protected switches are included with their real value.

## 5. Admin endpoints (owner only)

All live under `/api/v1/admin/capabilities`. Reads need the owner. Every write also needs the always-on admin
second step (`X-Admin-Mfa`, same as `PUT /admin/modules/{id}`) and writes one `audit_log` row in the same
transaction.

Error answers: 404 unknown id or plan; 409 protected; 422 bad body (for example a plan grant on a `switch`
capability). Each has `{"detail": "<plain English>"}`.

### 5.1 `GET /admin/capabilities` (list)

```json
{
  "plans": ["free", "pro"],
  "capabilities": [
    {
      "id": "picks.sizing",
      "label": "Suggested quantity and ₹ amount",
      "description": "Splits a budget the user types in across today's picks.",
      "group": "Picks",
      "module": null,
      "kind": "plan",
      "protected": false,
      "override_supported": true,
      "default": true,
      "env_var": null,
      "deployment": {"allowed": true, "source": "default"},
      "override": null,
      "plans": {
        "free": {"allowed": false, "source": "default"},
        "pro":  {"allowed": true,  "source": "plan_map"}
      },
      "routes": ["GET /signals/top-picks"]
    }
  ]
}
```

- `deployment.source` is `default` or `env`.
- `override` is null, or `{"state": "off", "reason": "...", "by": "naresh", "at": "<ISO IST>"}`.
- `plans.*.source` is `plan_map` (a `plan_capabilities` row), `legacy_plan` (`subscription_plans`) or `default`.
- For `kind=switch`, `plans` is null.

### 5.2 `PUT /admin/capabilities/{id}/override` (set or clear the override)

Request:
```json
{"state": "off", "reason": "pausing Model Lab while it is reworked"}
```
- `state` is `"off"` or `"inherit"` (removes the row). `reason` is required, 3–200 characters.

Response: the capability's list entry (as in 5.1), updated. Errors: 409 protected, or 409 when `override_supported` is false (`app.customer_screens`).

### 5.3 `PUT /admin/capabilities/{id}/plans/{plan}` (set a plan grant)

Request:
```json
{"allowed": true, "reason": "Free gets market mood"}
```

Response: the updated list entry. Errors: 409 protected; 422 for a `switch` capability.

### 5.4 `DELETE /admin/capabilities/{id}/plans/{plan}` (back to the inherited grant)

Query: `?reason=...`, required. Removes the `plan_capabilities` row. Response: the updated list entry.

### 5.5 `POST /admin/capabilities/revert/{audit_id}` (undo one change)

Body: `{"reason": "..."}`. Puts back the `before` state recorded in that audit row. Before restores the row; null
removes it. This writes its own audit row. Errors: 404 if the row isn't a capability change; 409 if the
capability is protected now.

### 5.6 `GET /admin/capabilities/audit?limit=50` (recent changes)

```json
{"changes": [ <audit row, section 6>, ... ]}
```
Newest first. `limit` is 1–200.

### Existing Plans Manager (`PUT /admin/plans/{key}`)

Same request and response as today.
- Feature toggles are saved as `plan_capabilities` rows through the same code path as 5.3 (one store, one audit
  trail). Each toggle whose resolved value changes writes one row and one `capability.plan_map` audit row
  (reason `"Plans Manager"`); unchanged toggles write nothing. The existing `plans.edit` row is still written.
  Limits stay in `subscription_plans`, whose `features` are kept in step for rollback.
- Changed 2026-12-08 (coordinator decision): this route now needs the same always-on second step
  (`X-Admin-Mfa`) as the capability writes. The shared API key can no longer save plan toggles.
- `GET /admin/plans` and `/me/plan` return the resolved values in their existing shapes.

## 6. `audit_log` row per change

The existing table, via `services/audit.record`; no new columns.

| Column | Value |
|---|---|
| `action` | `capability.override`, `capability.plan_map` or `capability.revert` |
| `target_type` | `capability` |
| `target_id` | `<id>` for an override, `<id>@<plan>` for a plan grant |
| `before` | `{"state": "off" or null, "reason": ...}` for an override; `{"allowed": bool or null, "source": "plan_map" / "legacy_plan" / "default"}` for a plan grant |
| `after` | **never null**: the same shape after the change, plus `"reason"`; a revert adds `"reverts": <audit_id>` |
| `actor_user_id`, `actor_label` | from the credential, never from the body |

Inherited state ("no row") is shown **inside** the object, never as a null object: `"state": null` for an
override set back to `inherit`, `"allowed": null` (with the inherited `source`) for a deleted plan grant. So
every history line keeps its reason, and every change is revertible. (Changed 2026-12-08, review L2.)

Examples:
```json
{"action": "capability.override", "target": "picks.view",
 "before": {"state": "off", "reason": "data problem"}, "after": {"state": null, "reason": "data fixed"}}
{"action": "capability.plan_map", "target": "picks.sizing@free",
 "before": {"allowed": true, "source": "plan_map"}, "after": {"allowed": null, "source": "default", "reason": "promo over"}}
```

Example plan-grant row as served by 5.6:
```json
{"id": 9182, "ts": "2026-12-09T10:04:11+05:30", "actor": "naresh", "action": "capability.plan_map",
 "target": "screens.digest@free", "before": {"allowed": null, "source": "default"},
 "after": {"allowed": true, "source": "plan_map", "reason": "trial: digest for Free"}}
```

## 7. Tables (one additive migration; owner approval before merge)

```
capability_overrides
  capability_id  varchar(64)  primary key
  state          varchar(8)   not null  check (state = 'off')
  reason         varchar(200) null
  updated_by     varchar(128) null
  updated_at     timestamptz  not null default now()

plan_capabilities
  plan_key       varchar(16)  not null
  capability_id  varchar(64)  not null
  allowed        boolean      not null
  reason         varchar(200) null
  updated_by     varchar(128) null
  updated_at     timestamptz  not null default now()
  primary key (plan_key, capability_id)
```

- Both tables are new and start empty. Nothing existing is altered.
- The downgrade drops both tables. It is tested by the migration drill (#769).

## 8. Backend enforcement

- `require_capability("<id>")` is a FastAPI dependency for routes. For jobs, `capability_allowed_for_system("<id>")`
  applies layers 1–3 (no plan or role).
- The plan gate in `api/deps.py` reads `routes` from the registry instead of `ROUTE_RULES` and `brain_route_access`.
  The same 403 texts are kept.
- `api/module_capability.py` checks a module's capability ids through the registry.
- Release-switch callers (`promotion_refusal`, `ALLOW_SIGNUP` checks) read the registry's deployment layer, which
  gives the same values as today.
- **Exception:** `brokers/kite.py` keeps reading `ALLOW_REAL_HOLDINGS_ORDERS` itself (that file is frozen); the
  registry only mirrors it as protected.

Proof that nothing changed: characterization tests written **before** the move capture today's access per role
(owner, tester with plans on and off, member Free, member Pro, scoped key, API key) for every listed route. They
must stay identical. The entitlement-matrix test then checks every plan × capability server-side.
