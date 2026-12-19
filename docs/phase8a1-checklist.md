# Phase 8a.1: beta tester invites and feedback

A small step after 8a, before billing (8b). While Tablyx is in beta, restaurants join by invitation. Testers get
a plan free until a date, and can send feedback from inside the app.

Decisions:
* **Sign-up is invite-only** (`POS_SIGNUP_MODE=invite`, the default). `/admin/register` without an invite says sign-up is
  by invitation. Set `POS_SIGNUP_MODE=open` to let anyone sign up again (on `POS_SIGNUP_PLAN`).
* **Testers get a plan free until a date.** The invite sets the plan (Group by default) and the "free until" date. The
  restaurant is marked as a beta tester (`tenants.beta_until`) until then.
* **A "Send feedback" button** appears in the admin app and on the POS for beta testers only. Messages go to the
  platform portal; the restaurant's staff cannot read them back.

**Gate: "an invited restaurant can sign up, is a beta tester on its plan, and its feedback reaches the portal"**: met.
* Checked by `tests/test_beta_8a1.py` (9 tests) and the `e2e/beta8a1.mjs` browser walkthrough.

## What was built

| Item | Where |
| --- | --- |
| Beta invites | Portal **Beta invites**: email (optional; if given, only that email can use it), plan, free until (up to 2 years ahead), link valid for 1 to 90 days (default 14), note. The link (`/admin/register?invite=…`) is shown **once**, with a copy button. Only a SHA-256 hash of the token is stored. The list shows pending, used (with the restaurant), expired and withdrawn invites. A pending invite can be withdrawn, with a reason |
| Invite-only sign-up | `/admin/register` asks the server for the sign-up mode. With an invite link it shows the beta terms (plan, free until), fills in and locks the invite's email, and sends the invite with the sign-up. Without one, in invite mode, it shows the "by invitation" message. The server enforces it either way (`invite_required`) |
| One use per invite | The invite row is locked during sign-up. It is marked used in the same transaction that creates the restaurant, so a failed sign-up (for example, email already taken) leaves it usable |
| Beta tester flag | `tenants.beta_until`. Shown in the portal (badge, a **Beta** filter on Restaurants, a "Beta testers" count on Home, a "Beta ends soon" flag 14 days before), on the restaurant's **Plan & limits** page and in `/auth/me` |
| Set or end the beta | Restaurant page → **Beta tester** card: set or move the date, or end the beta, each with a reason (`tenants.plan`: owner and billing). Onboarding a restaurant from the portal can set a beta date too |
| Feedback button | Admin top bar and POS top bar, beta testers only. Sends the message with the sender's name, the app (admin or POS) and the screen. Kitchen screens and boards cannot send (no person to answer). 10 messages per person per 10 minutes |
| Feedback in the portal | Portal **Feedback** (all restaurants, "only not handled" by default), the restaurant page's **Feedback** card, and a "Feedback to read" count on Home. **Mark handled** records who handled it |
| Audit | `platform.invite_created`, `platform.invite_revoked`, `platform.invite_used` (actor "invite link"), `platform.beta_changed`, `platform.feedback_handled` |

## Platform roles

| Permission | Owner | Billing | Support |
| --- | --- | --- | --- |
| Beta invites (create, list, withdraw) | ✓ | | ✓ |
| Read feedback | ✓ | ✓ | ✓ |
| Mark feedback handled | ✓ | ✓ | ✓ |
| Set or end a beta date | ✓ | ✓ | |

## Data

* `beta_invites` is platform data (no tenant). It stores the token hash, email, plan, free until, expiry, creator,
  use (when, which tenant) and withdrawal (when, why). The app role can select, insert and update; it cannot delete.
* `tenant_feedback` is tenant data with RLS (`tenant_id = app_current_tenant()`). The portal reads it across tenants
  through the `platform_feedback(only_open, max_rows)` `SECURITY DEFINER` function, like `platform_tenant_overview()`.
* `platform_tenant_overview()` now also returns `beta_until`.
* Migration `c5d6e7f8a9b0`. Its downgrade drops both tables and the column, and restores the 8a overview function.

## Demo

`scripts/reset_demo.py` now signs the demo restaurant up through a one-hour Group invite, free for 90 days. So the
demo is a beta tester and the **Feedback** button shows in the admin app and on the POS.

To make an invite: sign in at `/platform`, open **Beta invites → New invite**, and copy the link.

## For 8b (billing)

* Beta testers must not be charged, and must not become read-only when the 14-day trial ends, before `beta_until`.
  After that date they follow the normal trial and billing rules.
* Decide what testers see as the date gets near: an in-app notice, an email, or both.

## Not done

* Invite emails are not sent by Tablyx; staff send the link themselves. (The email provider test is on hold.)
* No feedback replies from the portal. Staff answer by email or phone for now.
