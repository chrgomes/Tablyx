# Phase 7c: targets, alerts, scheduled reports and multi-location comparison

7c adds the management layer on top of the 7a/7b KPI engine. It covers KPI targets with a change history, alert
rules that fire once per breach (in the app and by email), saved report views, scheduled report emails and the daily
summary, a locations comparison report, marketing spend (customer acquisition cost), each user's own dashboard cards,
and saved comparison periods. A background worker closes each business day, stores its KPI values and checks the
alert rules.

Decisions (follow the Phase 7 plan): live queries for reports (stored values feed alerts, emails and the trend API
only), no outside AI service, no operating-expense entry, and email through the existing message outbox. Without
SMTP on the server, messages are recorded as **skipped**; nothing is simulated.

**Gate: "email channel tested; each alert rule fires once per breach"**: met in tests. The email test is a real SMTP
round trip: messages go through the outbox to an SMTP server on localhost, then the test reads the subject, body and
PDF attachment. A test against a real email provider is on hold, like the Stripe test.

| Spec item | Status | Where |
| --- | --- | --- |
| KPI targets | Done | **Analytics settings → Targets** (`analytics.manage`). A target applies to one location, or to all of them for someone with access to every location. Amounts and counts are **per open business day** and scale with the period (summed over locations); rates, averages and times apply as they are. Cards show "Target $X · met / missed" |
| Target change audit | Done | Every set or removal is audited (`analytics.target_set` / `analytics.target_removed`, with old and new values). **Targets → Change history** lists who, when, from and to |
| KPI names, visibility, order | Done | **Analytics settings → KPI names & order** (`analytics.manage`). A label applies everywhere (cards, reports, exports). Hiding and order apply to dashboards (Today and the Reports overview); reports still list every KPI. Formulas never change |
| My dashboard | Done | **Analytics settings → My dashboard**: each person picks the cards on their own Reports overview and their order |
| Alert rules | Done | **Analytics settings → Alert rules** (`analytics.manage`): a KPI, below or above a level, one or every location, checked **at day close** (each finished business day, about two hours after closing) or **live** (today so far, every 5 minutes while open), with a severity and email recipients |
| Fires once per breach | Done | An alert stays open while the figure stays past the level, and the rule stays quiet at that location until then. When the figure is back within the level the alert resolves, and a later breach fires again. No data means no change. Changing a rule's test closes its open alerts. Live alerts close when a new business day starts |
| Alerts in the app | Done | **Alerts** page (open / not acknowledged / all, per location), and open, unacknowledged alerts head the **Today → Needs attention** list with an **Acknowledge** button (audited) |
| Alerts by email | Done | The rule's recipients get "Alert: {KPI} at {location}" through the outbox, but only those who are active, have an email address, `analytics.view`, the KPI's own permission and access to the location |
| Saved views | Done | **Reports → Save view** saves the tab and filters (the period moves with the calendar). Views can be shared with colleagues who can open them; **Saved views…** opens one |
| Scheduled reports | Done | **Analytics settings → Scheduled reports**: daily (the previous business day), weekly (last week) or monthly (last month), at a local hour, with a PDF, Excel or CSV file or a summary only. **Send now** builds and queues it at once. A schedule runs as its creator, with their access at send time. People who could not open the report themselves are skipped and the schedule says so; files go only to people allowed to export. Sending to others needs `analytics.manage` |
| Daily summary email | Done | **Scheduled reports → Add a daily summary email**: yesterday at each location against the same weekday last week, with targets met or missed and the alerts fired, in the email body (and the file if one is chosen) |
| Multi-location comparison | Done | **Reports → Locations** (`analytics.compare`): each location side by side (net sales, transactions, averages, gross profit, food, labour and prime cost, sales per labour hour, ticket time, voids, new customers, acquisition cost) and the combined total. Exports to CSV, Excel, PDF. Managers see only their locations |
| Marketing spend / customer acquisition cost | Done | **Analytics settings → Marketing spend** (`analytics.financial` to see, plus `analytics.manage` to change; audited): a monthly amount per location, spread over the month's days. New KPIs: **new customers** (customers whose first closed order falls in the period, at that location), **marketing spend** and **customer acquisition cost** (spend ÷ new customers). The note says which months have no spend entered |
| Saved comparison periods | Done | **Analytics settings → Comparison periods**, then **Reports → Compare with → Saved periods** |
| Background worker and day close | Done | `analytics/jobs.py`, run by the existing worker loop about once a minute. A business day closes two hours after closing time. Its values (every tracked KPI, with completeness) are stored in `kpi_measurements` and recomputed once more after the next day begins (`final`). The worker catches up on up to 14 missed days (no older alerts are replayed) and records closed days. `GET /analytics/measurements` returns the stored values |

## How it works for the restaurant
1. **Analytics settings → Targets**: set the daily figures you aim for (net sales, labour %, ticket time…).
2. **Alert rules**: for example "Labour cost % above 32, at day close, email the GM" or "Average ticket time above 15
   minutes, live".
3. **Scheduled reports → Add a daily summary email** and pick who gets it. Ask your administrator to set the server's
   SMTP settings (`POS_SMTP_HOST`, `POS_SMTP_FROM`, …), otherwise emails are recorded as skipped.
4. **Reports**: save the views you use, and use **Locations** to compare sites.
5. **Marketing spend**: enter each month's spend to see what a new customer costs.

## Known limits / to confirm
* Live alert rules read today so far, so a "below" rule (for example net sales below $1,500) is breached early in the
  day. Use day-close rules for amounts and live rules for rates, times and counts that should stay under a level.
* A schedule's period presets are fixed: yesterday, last week, last month. A schedule's hour is local to the report's
  first location.
* Stored measurements are for alerts, emails and the trend API; the Reports pages keep reading live data (the
  plan's decision), so a corrected order changes reports immediately and the stored value at the final recompute.
* Forecasts and anomaly detection come in **7d**.

## Tests
* Backend: `backend/tests/test_analytics_7c.py` (10 tests):
  * targets scaled per business day, met or missed, history with old and new values, removal;
  * KPI labels, hiding and order, and personal dashboard cards;
  * day close storing KPI values;
  * a rule firing **once** across repeated worker passes, emailed through a real local SMTP server, shown on Today
    and acknowledged once; then breach → quiet → resolve → fire again;
  * a live rule checked every 5 minutes and closed with the day;
  * email recorded as skipped (not faked) without SMTP;
  * a scheduled daily summary emailed with its PDF, with an ineligible recipient skipped, `next_run_at` at 7:00
    local, the worker sending it when due, and a weekly Excel schedule;
  * who may schedule and change settings;
  * marketing spend and customer acquisition cost;
  * the locations comparison and its export;
  * tenant isolation of the new tables and the worker's tenant finder.

  `test_analytics.py` and `test_analytics_ops.py` now read 7 days in two tests that used "today". Those tests
  failed in the hour after opening, when the test's 90-minute-old shift fell in the previous business day.
* Browser: `frontend/e2e/analytics7c.mjs`:
  * a target set in settings shows on the card;
  * a renamed KPI shows on the card;
  * a saved view and the Locations tab;
  * a live rule fired by the running worker **once** over two worker passes, acknowledged on Today and listed on
    Alerts;
  * a daily summary email added and sent now;
  * personal dashboard cards.

  It removes what it created.
