# ADR 0015 — Automation switches in Settings, capped by the server

- **Status:** Accepted (R1.7, 2026-11-28)
- **Context:** Live publishing, link comments and daily planning were environment variables on
  the NAS. Turning them on or off meant editing `.env` over SSH with sudo and recreating two
  containers, which the operator asked to do from the app instead.

## Decision

Each organization has its own switches (`organizations.live_publishing_enabled`,
`comment_automation_enabled`, `daily_plan_enabled`, `daily_plan_hour`), changed by admins in
**Settings → Automation**, audited as `organization.automation_switches`.

The environment flags stay, as a **server cap**: live publishing runs only when
`META_LIVE_PUBLISHING_ENABLED` **and** the organization switch are on; the same for comments
with `META_COMMENT_AUTOMATION_ENABLED`. The operator sets the cap once; setting it to `false` is
the emergency off that works without the app (a broken UI or a misused admin account cannot
publish). Daily planning has no cap: it never publishes by itself.

Every check goes through `affilio.modules.identity.automation`. All switches start off.

The deploy guard (`scripts/nas-deploy-remote.sh`) no longer refuses just because the cap is
on: it refuses while any organization has live publishing on or a Reel upload is in flight, and
whenever that cannot be checked.

## Consequences

- After migration `0023_automation_switches`, nothing publishes or comments until an admin turns
  it on in Settings, whatever `.env` says.
- `AUTOPILOT_DAILY_PLAN_ENABLED` and `AUTOPILOT_PLAN_HOUR` are removed; left in a `.env` they are
  ignored.
- Before a deployment, switch live publishing off in Settings (not in `.env`).
