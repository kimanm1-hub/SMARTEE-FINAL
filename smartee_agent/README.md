# Smartee Spots AI Coordinator -- Claude rebuild

Full conversational agent on the Claude API with tool use. The conversation
design (session-level parent contact collected once and confirmed,
per-child intake, "any day/any time" flexibility, asking about additional
children, coordinator email only after explicit confirmation) was validated
in a browser prototype before being built here -- see "Why some things
aren't hand-coded" below for what that means for this version.

## Why it's built this way

- **Claude API + tool use, not the Claude Agent SDK.** The Agent SDK is
  built for autonomous coding-style agents (reading files, running bash).
  This is a business-workflow agent (intake -> match -> handoff -> email),
  which is exactly what tool use on the plain Messages API is for --
  smaller, cheaper, and more explainable.
- **The matching logic is 100% deterministic Python (`matching_engine.py`),
  not the LLM.** Claude never decides whether a tutor is a fit -- it calls
  `find_tutor_matches`, gets back real Strong Fit / Possible Fit / Not a
  Fit / More Information Needed categories with evidence, and narrates
  those results in plain language.
- **The coordinator email is also deterministic (`emailer.py`).** Claude
  decides *when* to send it (and only after the person explicitly
  confirms), but the actual content -- parent/student info, the real match
  data, the recruitment gap -- is built from database rows, not generated
  by the model. The one artifact a human coordinator acts on should never
  be able to contain a hallucinated detail.
- **SQLite instead of reading the .xlsx live.** Same data, but queryable
  and fast. Matches the project's own documented roadmap: Spreadsheet ->
  Python -> SQLite -> AI agent.
- **Haiku by default**, since this is a high-volume, low-complexity
  customer-service workflow, not a task needing a large model's deeper
  reasoning. Change `SMARTEE_MODEL` if you want to try a different model.

## Why some things aren't hand-coded

A browser-based prototype was used to nail down the conversation design
before this file existed. That prototype had no LLM at all -- it was
discovered that tool-calling through that specific sandbox was unreliable
(it fabricated fake tool calls and results in testing), so every part of
the conversation -- multi-field extraction, phone/name validation,
off-topic redirects, "any day" recognition -- had to be hand-written in
JavaScript to work around that.

This file talks to the real production Claude API with a real key, a
different code path that isn't expected to have that same failure mode.
So Claude's own language understanding is trusted here for things like
recognizing several answers in one message, handling a correction
("actually my phone number is..."), or redirecting an off-topic question --
the system prompt states the rules, and the model applies them, rather than
regex trying to. The one thing that is NOT left to the model: format
validation (exactly 10 digits for a phone number, a real first+last name,
a valid email shape) is enforced in the tool functions themselves
(`agent.py`'s `_validate_*` helpers), the same "don't just trust the
model got the format right" principle the prototype used throughout.

If anything here behaves oddly, the browser prototype (kept in the same
conversation this was built in) is still a fast way to test whether a
given conversational scenario "should" work a certain way, before deciding
whether it's a prompt problem or a tool problem here.

## Files

| File | What it does |
|---|---|
| `migrate_to_sqlite.py` | Reads the tutor workbook, builds/refreshes `smartee.db` |
| `matching_engine.py` | Deterministic Strong/Possible/Not-a-Fit rules engine, no LLM |
| `emailer.py` | Builds and sends coordinator emails (per-request and weekly digest), no LLM |
| `agent.py` | Claude tool-use loop + Smartee's personality/system prompt |
| `app.py` | Local Streamlit chat UI for testing (NOT the production embed) |
| `bookings.py` | Tracks real bookings, sessions, payments, and tutor stickiness (repeat demand), no LLM |
| `coordinator_dashboard.py` | Streamlit app for a coordinator to log bookings, review sessions, mark payments |
| `tutor_portal.py` | Streamlit app for a tutor to log their own sessions -- access-code gated to their own bookings only |
| `weekly_gap_digest.py` | Standalone script: emails a ranked recruiting-gap summary. Meant to run on a schedule, not interactively -- see below |
| `backup.py` | Takes/lists/restores `smartee.db` snapshots into `backups/`, no LLM |
| `conv_log.py` | Logs every Smartee conversation turn for later review in the dashboard, no LLM |
| `security.py` | Dashboard login lockout after too many failed password attempts, no LLM |
| `access_codes.py` | Shared hashing logic for tutor portal access codes, used by both migration and regeneration |
| `usage_guard.py` | Abuse/cost guardrails on the parent chat -- turn cap, message-length cap, daily API call budget, no LLM |
| `job_tracking.py` | Records whether the daily backup and weekly gap digest actually ran recently, no LLM |
| `daily_backup.py` | Standalone script: takes a backup. Meant to run on a schedule, not interactively -- see below |
| `audit_log.py` | Real record of who/what changed real data and when (bookings, cancellations, priority changes, access-code regeneration), no LLM |
| `db_utils.py` | Shared WAL-mode SQLite connection helper used by every DB-touching module except `backup.py`'s own backup-copy connections |
| `theme.py` / `.streamlit/config.toml` | Shared warm/friendly visual theme (colors, font, rounded cards, branded header) for all three Streamlit apps |
| `reset_demo_data.py` | Wipes and rebuilds `smartee.db` with a clean, realistic demo state -- run before showing this to anyone |
| `launch_all.py` | Starts all three Streamlit apps at once on fixed ports, instead of three separate terminals |
| `DEMO_SCRIPT.md` | A guided walkthrough for demoing the three apps to someone |
| `zip_coords.py` | Generated table of Clark County ZIP-code center coordinates, used to estimate driving distance from a tutor's base ZIP(s) to a family |
| `TUTOR_DATA_REVIEW.md` | What in the 16 real tutor profiles was copied as-is vs. inferred vs. missing -- the checklist for confirming the roster |
| `tests/` | Automated pytest suite covering matching, bookings, capacity, cancellation, deletion, duplicate detection, access codes, lockout, usage guardrails, job tracking, and backups -- see "Running the tests" below |
| `data/tutor_workbook.xlsx` | Copy of the source workbook |
| `smartee.db` | Generated SQLite database. Running `migrate_to_sqlite.py` again now only refreshes the tutor roster -- real client needs, matches, gaps, and bookings are preserved, not wiped. New columns added to an existing table also get added automatically (via `ADD_COLUMNS_ON_UPGRADE`) without losing existing data -- verified this directly: built a database, manually reverted `sessions` to an older schema with a real row in it, re-ran migration, and the row survived with the new columns added |

## Setup

```bash
python -m venv venv
venv\Scripts\activate          # Windows
pip install -r requirements.txt

# Set your Anthropic API key (Windows Command Prompt):
setx ANTHROPIC_API_KEY "your-key-here"
# then open a NEW terminal window so the variable takes effect

python migrate_to_sqlite.py
streamlit run app.py
```

## Setting up the coordinator dashboard password (optional)

`coordinator_dashboard.py` holds every parent's contact info, booking and
payment records, and the ability to regenerate a tutor's access code --
for any real use it should sit behind a password. Locally, with nothing
on the network to protect it from, you can leave
`COORDINATOR_DASHBOARD_PASSWORD` unset entirely and the dashboard skips
the login screen and opens straight up -- which is what it does out of
the box now.

To turn the login screen back on (e.g. before showing this to anyone, or
once this is running anywhere besides your own machine):

```bash
setx COORDINATOR_DASHBOARD_PASSWORD "choose-a-real-password"
```

(same pattern as `ANTHROPIC_API_KEY` -- close and reopen your terminal
after setting it, then restart the app). This is a single shared
password, not a real per-person login system -- fine for one coordinator
using this locally, not something to treat as production-grade security.
Once this moves to Supabase, real per-person auth and Row Level Security
should replace this entirely, same caveat as the tutor portal's access
codes.

## Setting up the coordinator email (optional -- works fine without it)

Without this, `send_coordinator_email` will tell Smartee the request is
saved but couldn't be emailed yet -- nothing breaks.

1. Turn on 2-Step Verification on the Gmail account that will send the
   emails (currently matthewgkim46060@gmail.com for both sending and
   receiving -- override with `SMTP_USER` / `COORDINATOR_EMAIL` env vars
   if that changes).
2. Generate an App Password at myaccount.google.com/apppasswords.
3. `setx SMTP_APP_PASSWORD "your-16-character-app-password"`, then open a
   new terminal.

## Coordinator dashboard -- tracking real bookings and tutor stickiness

Run with:

```bash
streamlit run coordinator_dashboard.py
```

This is a completely separate app from `app.py`. Smartee (the chat) proposes
matches; it has no way to know whether a family and tutor actually followed
through in the real world, so it never writes booking data itself. A human
coordinator uses this dashboard to:

1. **See what's actually waiting on them** -- the "Log a new booking" tab
   opens with a real pending-requests queue (every request without an
   active booking yet, with Smartee's top suggested tutor shown inline),
   instead of having to remember details from an email and hunt through
   every request ever created. The booking form itself only offers
   requests from that queue, so the same request can't accidentally get
   double-booked.
2. **Log sessions** as they happen (or review ones tutors logged themselves
   -- see below), and update status (Active / Completed / Cancelled) as an
   engagement evolves. Each booking shows its full session history
   (including notes), tagged by who logged it. The list is searchable by
   student or tutor name.
3. **Mark payments** -- each session tracks whether the parent paid and
   whether the tutor was paid, separately. The "Unpaid sessions" tab
   surfaces anything outstanding on either side.
4. **See recruitment gaps directly** -- the same ranked data
   `weekly_gap_digest.py` emails, visible any time in its own tab instead
   of only once a week.
5. **See every tutor at a glance** -- a sortable table of all tutors'
   capacity and status, before drilling into one to edit. Each tutor's
   access code for `tutor_portal.py` is shown right there too, with a
   one-click way to regenerate it if a code ever leaks.
6. **See the stickiness report** -- tutors ranked by how many sessions
   families keep coming back for, now including how many of their sessions
   were self-reported. This is the "real success is repeat demand" metric:
   a tutor whose bookings average 8 sessions and rarely get cancelled is
   doing something an interview alone can't measure.

## Keeping Smartee's view of tutors current

Two related gaps that are now fixed:

**Capacity updates automatically.** Confirming a booking in
`coordinator_dashboard.py` now increments that tutor's `current_students`
(and recomputes `remaining_capacity`) immediately -- no separate step
needed to "tell Smartee." Marking a booking Completed or Cancelled frees
the slot back up the same way. `create_booking` also now refuses to
confirm a booking for a tutor who's already at capacity, catching an
overbooking mistake before it happens rather than after.

**Availability changes take effect immediately, without touching the
workbook.** The "Manage tutor availability" tab in the coordinator
dashboard lets a coordinator update a tutor's days, times, subjects,
format, service area, max drive miles, capacity ceiling, or Active/Inactive
status directly -- and the very next `find_tutor_matches` call reflects it.
No re-running `migrate_to_sqlite.py` needed for a quick real-world change
like "Sophia can't do Fridays anymore." The workbook re-import is still the
right path for bulk changes (e.g. onboarding several new tutors at once).

## Tutor portal -- letting tutors log their own sessions

Run with:

```bash
streamlit run tutor_portal.py
```

A third, separate app. Each tutor gets a 6-character access code
(generated during migration, stable across future workbook updates, and
regeneratable any time from the coordinator dashboard's "Manage tutor
availability" tab if one leaks) that logs them into a view showing ONLY
their own bookings -- never another tutor's students or contact info.

**What a tutor can actually do here:**
- Log a session for any of their active students, with a confirmation
  step first (so a misclick can't silently create an entry).
- See their own full session history for each student -- every date, their
  own payment status, and the parent's payment status (read-only -- they
  can see it, but can't mark it themselves, since that's not something
  they can honestly attest to).
- Flag a session as wrong if they made a mistake logging it. This is
  deliberately NOT a self-edit -- the original entry stays exactly as
  logged, and the flag (with their note explaining what's wrong) shows up
  as an actionable item at the top of the coordinator dashboard until
  resolved. Editable history would undermine the whole point of a paper
  trail on a metric that judges the person self-reporting it.
- See past (Completed/Cancelled) engagements too, read-only, not just
  active ones.

**Why this is trustworthy despite being self-reported:** every session a
tutor logs is tagged `logged_by: tutor` in the database, never hidden --
nothing here allows a tutor to log a session invisibly. A coordinator can
filter to tutor-reported sessions in the dashboard and spot-check anyone
whose numbers look off. A tutor also can't mark the *parent's* payment as
complete when self-logging -- only their own -- since that's not something
they can honestly attest to; a coordinator confirms that side separately.

**Honest limitation:** the access code is a lightweight shared secret, not
real password authentication. Fine for an internal tool with a small
trusted group of tutors right now. Once this moves to Supabase, real
per-tutor auth and Row Level Security should replace this entirely -- same
caveat as the rest of the "not yet built" access-control items below.

## Weekly recruiting-gap digest (optional)

`weekly_gap_digest.py` emails a ranked summary of the most common
recruiting gaps from the last 7 days -- what subject/grade/area/format
combinations keep showing up with no confident tutor match. Test it
manually first:

```bash
python weekly_gap_digest.py
```

This app has no server running in the background, so nothing sends this
automatically on its own -- something outside Python needs to trigger it
weekly. On Windows, use Task Scheduler:

1. Open Task Scheduler -> Create Basic Task.
2. Name it something like "Smartee weekly gap digest". Trigger: Weekly,
   pick a day/time.
3. Action: "Start a program". Program/script: the full path to your
   `python.exe` (find it by running `where python` in the terminal).
   Arguments: `weekly_gap_digest.py`. Start in: the full path to this
   `smartee_agent` folder (required, or it won't find `smartee.db`).
4. Finish, then right-click the new task -> Run, to confirm it actually
   sends before trusting the schedule.

Once this moves to Supabase, its built-in cron feature would replace Task
Scheduler as the trigger -- the query and email logic in `emailer.py` and
`weekly_gap_digest.py` stay the same either way.

## Updating tutor / client data

1. Edit `data/tutor_workbook.xlsx` (or replace it with a new file using the
   same column headers -- `Tutors` and `Client Needs` sheets).
2. Re-run `python migrate_to_sqlite.py`. It refreshes the `tutors` table
   from the workbook (existing tutors keep their access codes). Requests,
   matches, gaps and bookings Smartee already created are left alone, and
   a pre-migration backup is taken first. Only `python reset_demo_data.py`
   wipes everything.

## Known difference from the workbook's sample "Matching Engine" sheet

The 690 sample rows in that sheet look like they were generated once as an
illustrative example (static text, not live formulas), and don't always
follow the "Matching Rules" sheet's table exactly in edge cases. This
rebuild follows the **Matching Rules sheet** literally and consistently,
plus one addition validated in the prototype: being exactly one grade
outside a tutor's range is "Possible Fit" (a coordinator can ask about an
exception), not an automatic "Not a Fit". The overall-category algorithm
is documented in detail at the top of `matching_engine.py`.

## Priority, cancellation, and data deletion

- **Priority** was already a field on every request (from the source
  workbook) but nothing used it anywhere. The pending-requests queue now
  sorts High priority first, a coordinator can change a request's priority
  directly, and it shows in the coordinator email whenever it's not the
  Medium default (no point cluttering every email with the common case).
- **Cancellation** -- a parent can now ask Smartee to withdraw a request
  they no longer need ("we found someone else"), or a coordinator can do
  the same directly in the dashboard. Both call the same shared function
  (`bookings.cancel_need`), so the rule lives in one place: refuses to
  cancel a request that already has a real active booking -- unwinding
  that is a coordinator's call, not something either surface does silently.
- **Deletion** backs up the privacy line Smartee states to every parent
  ("used only for tutor-matching purposes") with an actual mechanism. The
  "Privacy requests" tab permanently removes a request and everything tied
  to it -- matches, bookings, sessions, gap records -- with a two-step
  confirmation, since there's no undo. Verified the full cascade directly
  before shipping this: built a request with matches, a booking, two
  sessions, and a gap record all attached, deleted it, and confirmed every
  single row across every table was actually gone, with nothing else
  touched.

## Backups, the deletion-request bridge, duplicate detection, and dashboard visibility

Four gaps closed together, since there's only one coordinator right now (no
per-person login/audit trail needed) but every one of these was a real risk:

- **Home/library is now visible in the dashboard**, not just the
  coordinator email. The pending-requests table in "Log a new booking" has
  a "Home/Library" column now, same data (`session_location_type`) that
  was already collected and already in the email.
- **Database backups.** `smartee.db` was a single file with zero
  protection against loss or corruption. `backup.py` takes a consistent
  snapshot (via SQLite's own backup API, not a raw file copy, so it's safe
  even mid-write) into a `backups/` folder next to `smartee.db`. This
  happens automatically once a day the dashboard is opened, and again
  right before every `migrate_to_sqlite.py` run (so a bad workbook or an
  unexpected schema change is always recoverable). A "Backups" tab in the
  dashboard also lets you back up on demand and download any backup file
  (e.g. to a USB drive or cloud storage) so it isn't only ever sitting on
  the same machine as the live database. Restoring is deliberately NOT a
  dashboard button -- it's rare and high-stakes, so it's a one-line command
  run by hand with the app closed (see `backup.restore_from_backup()`'s
  docstring).
- **Deletion-request bridge.** Before this, a parent could ask Smartee (in
  chat) to delete their data, and Smartee had no way to actually make that
  happen -- only the dashboard's "Privacy requests" tab could delete
  anything, and nothing connected the two. Smartee still can't delete
  anything itself (by design -- it can only ever read booking data, a
  coordinator or tutor portal writes it), but it can now call
  `request_data_deletion`, which flags a real, visible to-do
  (`deletion_requests` table) that shows as a banner at the top of the
  coordinator dashboard, the same pattern already used for flagged session
  corrections and open coaching notes. A coordinator still does the actual
  deletion in "Privacy requests," then marks the request resolved.
- **Duplicate-request detection.** A known gap since the start of the
  project: nothing stopped the same parent from submitting the same
  child's same-subject request twice (a retry after a slow reply, a second
  conversation weeks later). `create_client_need` now checks for an
  existing, non-cancelled request with the same contact info, student
  name, and subject before creating a new one -- if found, it tells
  Smartee instead of silently creating a duplicate, so Smartee can ask the
  parent whether this is the same request (and look up its status instead)
  or a genuinely separate one (and create it anyway, via
  `confirm_despite_duplicate`). Deliberately narrow -- it only flags a
  real same-child-same-subject repeat, not two different kids or two
  different subjects for the same family, which are both completely
  legitimate.

Verified all four with real data before shipping: confirmed
`session_location_type` actually renders in the dashboard table; ran
`migrate_to_sqlite.py` twice in a row and confirmed a `pre-migration`
backup file appears and existing data survives; created a request, asked
for its deletion by need_id AND separately by phone number with no
need_id, confirmed both show up as open banners and clear once resolved;
and created the same student/subject/contact request twice, confirmed the
second attempt is flagged as a possible duplicate instead of silently
creating N+1, then confirmed both `confirm_despite_duplicate=True` (same
child, same subject, intentional second request) and a genuinely
different subject for the same child are NOT blocked.

## Conversation transcripts, login lockout, hashed access codes, parent confirmations, and automated tests

Five more from the same round -- the "Meg problem" (soft vs. hard capacity)
was deliberately left as-is per explicit direction, so it's not part of
this batch.

- **Every Smartee conversation is now logged.** Before this, the only
  record of what Smartee actually told a parent was a screenshot someone
  happened to take. `conv_log.py` records every parent message, Smartee
  reply, and tool call/result to a `conversation_log` table, tagged with a
  `conversation_id` generated once per browser session in `app.py`. A
  request created during a conversation is linked to it
  (`conversation_needs`), so the dashboard's new "Transcripts" tab can show
  which conversation produced a given pending request, or just be browsed
  newest-first. Logging is best-effort -- a logging failure can never break
  a real conversation.
- **Coordinator dashboard login now locks out after repeated failures.**
  Previously the password could be guessed indefinitely. `security.py`
  tracks failed attempts (a single global counter, since there's one
  coordinator/password) and locks login for 5 minutes after 5 wrong
  attempts in a row, resetting automatically once the lockout expires or a
  correct password is entered.
- **Tutor access codes are now stored hashed**, not plaintext --
  `access_codes.py` salts and SHA-256-hashes every code
  (`access_code_hash`/`access_code_salt` on the `tutors` table), and
  `bookings.verify_tutor_access_code` checks a submitted code with a
  constant-time comparison, the same principle as checking a real
  password. Trade-off this creates, on purpose: an existing tutor's code
  can no longer be looked up again in the dashboard, only reissued
  (regenerating invalidates the old one). A brand-new tutor's plaintext
  code is shown exactly once, in a local
  `new_tutor_access_codes_<timestamp>.txt` file written by
  `migrate_to_sqlite.py` -- share it with that tutor, then delete the
  file.
- **Parents now get a direct confirmation once a booking is real.**
  Before this, a parent only found out a coordinator had confirmed a match
  by coming back to Smartee and asking. `bookings.create_booking` now
  emails the parent a plain confirmation (via the same Gmail SMTP setup
  already used for coordinator emails) the moment a coordinator confirms a
  booking in the dashboard. A notification failure (e.g. email isn't
  configured) is reported back but never blocks or undoes the booking
  itself.
- **A real automated test suite** (`tests/`, run with `pytest`) now covers
  the business logic that matters most: location/subject/grade/format
  matching including the Online-skips-location rule and the
  no-false-gap-claims rule, capacity sync on booking creation/completion,
  the hard never-recommend-a-full-tutor filter, cancellation refusing to
  fire over an active booking, the full cascade-delete, duplicate-request
  detection (and that it correctly ignores a different subject or a
  cancelled prior request), the deletion-request bridge, hashed
  access-code generation/verification/regeneration, dashboard lockout
  after repeated failures, and backup/prune behavior. Every test runs
  against a real, freshly migrated SQLite database in a temp directory
  (via `migrate_to_sqlite.migrate()` itself, not a mock), so it's
  exercising the real schema and seeding logic too, never touching the
  actual `smartee.db`.

### Running the tests

```bash
pip install -r requirements-dev.txt
pytest
```

## Abuse/cost guardrails, scheduled-job visibility, and stale requests

- **Abuse/cost guardrail on the parent chat** (`usage_guard.py`). Before
  this, `app.py` had no limits at all -- a runaway conversation, a huge
  pasted message, or a day of unusually heavy traffic could all run up
  real Claude API costs with nothing noticing. Three checks now run
  BEFORE any API call is made for a given turn: a conversation past ~50
  real messages gets redirected to "let's continue with a coordinator
  directly" instead of continuing forever; a single message over ~4,000
  characters gets rejected with a plain explanation instead of being sent;
  and once a day's total API calls cross a configurable budget (default
  500), Smartee stops calling the API entirely until the next day,
  telling the person to try again later or contact a coordinator. All
  three thresholds are environment variables
  (`SMARTEE_MAX_TURNS_PER_CONVERSATION`, `SMARTEE_MAX_MESSAGE_LENGTH`,
  `SMARTEE_DAILY_API_CALL_LIMIT`) so they can be tuned without a code
  change. This is NOT per-IP rate limiting (Streamlit doesn't expose that
  cleanly) -- that belongs with the real web server once this moves to
  the actual website embed.
- **Scheduled-job visibility** (`job_tracking.py`). The daily backup and
  the weekly recruiting-gap digest both run outside the interactive apps
  on a timer (Task Scheduler), and until now neither left any trace of
  whether it had actually run recently -- if Task Scheduler silently
  stopped firing, nobody would know until a backup turned out to be
  months stale. Both jobs now record their outcome (success/error + a
  detail) every time they run, and the coordinator dashboard shows a
  "Scheduled job health check" banner warning if backup hasn't succeeded
  in the last 48 hours, or the weekly digest in the last ~9 days, or if
  either has never run at all. Also added `daily_backup.py` -- a genuine
  scheduled-task entry point for backups (previously the only trigger was
  the dashboard happening to be opened that day); see the Task Scheduler
  setup below, same pattern as the weekly digest.
- **Stale pending requests.** A request that's sat unresolved for months
  looked identical in the pending queue to one from yesterday -- nothing
  flagged it as probably dead. `bookings.stale_pending_requests(days=30)`
  surfaces anything that's been waiting 30+ days as its own banner in the
  dashboard, with a one-click withdraw action, so old leads don't just
  pile up silently in the normal queue.

Verified all three with real data: ran the parent-chat guardrail checks
against a fake oversized conversation history and an oversized pasted
message, confirmed both are rejected before any API call is attempted
(no `ANTHROPIC_API_KEY` needed to prove it -- if the guardrail didn't
short-circuit first, the call would have raised instead of returning a
graceful message); set a job's last-run timestamp artificially far in the
past and confirmed the dashboard's staleness check actually flags it, and
confirmed opening the dashboard right after a stale backup doesn't mask
the problem by quietly backing up and showing "ran just now" before the
warning is computed; and created a 45-day-old request and confirmed it's
correctly flagged while a 5-day-old one and a cancelled one are not.

### Setting up the daily backup as a scheduled task (optional)

Same idea as the weekly digest below -- on Windows, open Task Scheduler
and create a daily trigger that runs:

```
python daily_backup.py
```

from this project's folder. Without this, backups still happen once a day
automatically whenever the coordinator dashboard is opened -- this task
just means they also happen on a day nobody opens it.

## Multi-window tutor availability, email reliability, an audit log, and tutor-portal lockout

- **Fixed a real matching bug: only the FIRST time window was ever
  checked.** A tutor whose availability was entered as two windows (e.g.
  "9:00 AM-11:00 AM, 3:00 PM-6:00 PM") was silently treated as only
  available 9-11am -- `matching_engine.parse_time_range` used `re.match`
  against the whole string, which finds the first comma-separated segment
  and ignores the rest. `parse_time_ranges` now parses every
  comma-separated segment independently (skipping any that don't parse,
  rather than failing the whole field), and `check_times` now checks the
  BEST overlap across every pair of windows on both sides, not just a
  single range per side. `parse_time_range` (singular) is kept as a thin
  wrapper for backward compatibility. Verified directly: a tutor available
  "9:00 AM-11:00 AM, 3:00 PM-6:00 PM" matched against a 4-5pm request now
  correctly comes back Strong Fit (60-minute overlap in the second
  window) -- before the fix this would have incorrectly shown no overlap
  at all.
- **Email retry + a real failure queue** (`emailer.py`). Before this, a
  transient SMTP/network hiccup just lost the email outright -- the error
  was reported back to whoever triggered it, but nothing retried and
  nothing kept track, so a parent booking confirmation or a coordinator
  alert could silently never arrive. Now: a retryable failure (dropped
  connection, timeout, etc.) gets up to 3 automatic attempts with a short
  delay; a non-retryable failure (bad credentials, say) fails immediately
  without wasting time retrying something that can't succeed; and if it's
  still failing after retries, it's queued in a new `failed_emails` table
  instead of just being dropped. The coordinator dashboard now shows a
  banner listing anything queued, with a "Retry all failed emails"
  button that calls `emailer.retry_failed_emails()`. (One real bug caught
  while building this: the original retryable-exception list included
  plain `OSError`, but in Python 3 `smtplib.SMTPException` -- including
  `SMTPAuthenticationError`, a genuinely permanent failure -- is itself a
  subclass of `OSError`. That would have silently retried auth failures
  too, defeating the whole point of having a non-retryable category.
  Fixed by removing the overly broad `OSError` and keeping only the
  specific transient exceptions.)
- **Coordinator action audit log** (`audit_log.py`, new `audit_log`
  table). A real record of who/what changed real data, and when: a
  booking created or its status changed, a request cancelled or deleted,
  a priority changed, a tutor's access code regenerated, a tutor's
  availability edited. `actor` distinguishes a coordinator acting
  directly in the dashboard from Smartee acting on a parent's explicit
  behalf (e.g. a parent-initiated cancellation through chat) -- both go
  through the exact same `bookings.py` functions, so `actor` is what
  tells them apart. Logging is best-effort (a logging failure never
  blocks the real action) and surfaced in a new "Audit log" tab on the
  dashboard, filterable by Need ID or Tutor ID. Verified against the real
  database: a coordinator-side `create_booking` and `update_need_priority`
  both logged with `actor="coordinator"`; a parent cancellation routed
  through `agent.tool_cancel_client_need` (the same path Smartee uses in
  chat) logged with `actor="parent"` on the same `need_id`.
- **Tutor portal access-code lockout** (new `tutor_portal_login_attempts`
  table). The coordinator dashboard already locked out after 5 wrong
  password attempts in a row; the tutor portal's access-code entry had no
  such protection and could be guessed indefinitely. `security.py` is now
  generalized to support independent lockout "scopes" (`dashboard` and
  `tutor_portal`), each backed by its own table, so a run of wrong tutor
  codes can never lock the coordinator out of their own dashboard, and
  vice versa. `tutor_portal.py` now shows the same "locked out for Nm Ns"
  message and attempts-remaining counter the dashboard already had.
  Verified: 5 failed tutor-portal attempts lock out that scope while the
  dashboard's own lockout check (including its default, no-argument call
  pattern, which still means `scope="dashboard"`) stays completely
  unaffected.

Running `python migrate_to_sqlite.py` is required after this update --
three new tables (`failed_emails`, `audit_log`,
`tutor_portal_login_attempts`) need to exist before `emailer.py`,
`audit_log.py`, or the tutor portal's lockout will work; it's safe to run
on an existing database (it only adds missing tables, never wipes real
data).

## Server-side identity check, a tool-call cap, WAL mode, and a day-range bug fix

Four gaps found by re-reading the agent/matching/database code specifically
for what wasn't covered yet, not reported by anyone:

- **`cancel_client_need` and `update_client_need` now verify identity
  server-side, not just via the system prompt.** Before this, the only
  thing stopping someone from cancelling or editing a request they merely
  knew (or guessed) the `need_id` of was the system prompt telling Claude
  to look it up by phone/email first -- a convention the model follows,
  not something the tool itself enforced. Now `conv_log.is_need_linked()`
  checks that the `need_id` actually surfaced in THIS conversation --
  either because it was created here, or because a real phone/email
  lookup (`get_request_status`) found it here -- before either tool will
  touch it; `run_turn` auto-links both cases (`create_client_need`'s
  result, and every `need_id` a `get_request_status` lookup returns) so a
  legitimate parent never has to do anything extra. A `need_id` stated in
  a conversation where it was never created or looked up gets a plain
  "I need to verify this is your request first" response instead of being
  cancelled or changed.
- **The tool-use loop inside one turn now has a ceiling, and re-checks the
  daily API budget on every round.** `agent.run_turn`'s loop used to call
  the real API for as long as Claude kept requesting tools, with no cap --
  and the daily budget (`SMARTEE_DAILY_API_CALL_LIMIT`) was only checked
  ONCE, before the loop started, so a single stuck/runaway turn could blow
  straight past it with nothing noticing until the next turn. Now
  `SMARTEE_MAX_TOOL_ROUNDS_PER_TURN` (default 12 -- ordinary turns resolve
  in 1-3) caps how many rounds one turn can take, and the budget is
  re-checked before every round, not just the first. Either limit ends the
  turn with a plain "let's get a coordinator to pick this up" message
  instead of continuing to spend.
- **SQLite WAL mode** (new `db_utils.py`, used by every DB-touching
  module except `backup.py`'s own backup-copy connections, which
  deliberately stay on a plain single-file connection -- see the comment
  in `backup.py` for why). `smartee.db` is shared by three separate,
  independently running processes (`app.py`, `coordinator_dashboard.py`,
  `tutor_portal.py`), and SQLite's default journal mode takes an exclusive
  lock on the WHOLE file during any write, blocking every other
  connection -- even a read -- until it commits. WAL mode lets readers and
  writers coexist instead, so a parent submitting a request at the same
  moment a coordinator confirms a booking no longer risks an intermittent
  "database is locked" error. `journal_mode` is a property of the database
  file itself, so this takes effect immediately on the existing
  `smartee.db` the first time anything reconnects to it -- no migration
  needed.
- **Fixed a real day-range parsing bug, same family as the earlier
  multi-window time bug.** `matching_engine.parse_days("Fri-Mon")` was
  meant to mean Fri/Sat/Sun/Mon, but `DAY_ORDER[i:j+1]` is just an empty
  slice whenever the range wraps past the end of the week (start index >
  end index) -- so a tutor who listed their availability that way would
  silently show as available on ZERO days instead of four. Fixed to detect
  a wrapping range and take from the start day to the end of the week plus
  from the start of the week through the end day.

Verified all four against a freshly rebuilt real `smartee.db`: created a
real request through `agent.tool_create_client_need`, confirmed stating
its `need_id` from an unrelated conversation gets refused while the
conversation that actually created it can cancel it fine, and confirmed
the same thing end-to-end through the real `run_turn` dispatch loop
(create, then cancel, same conversation, no extra lookup needed); drove a
fake Claude client that always requests a tool call and confirmed the
loop stops at exactly `MAX_TOOL_ROUNDS_PER_TURN` real API calls with a
graceful message, and separately that pre-loading the daily counter to 2
calls under the limit stops the loop after exactly 2 more rounds;
confirmed `PRAGMA journal_mode` reports `wal` on the real database file,
and that a read started while a write transaction is still open (not yet
committed) succeeds immediately instead of blocking; and confirmed
`check_days("Fri-Mon", "Sat, Sun")` now correctly comes back Strong Fit.

No `migrate_to_sqlite.py` run is required for this update -- no schema
changes, and WAL mode takes effect automatically on the next connection
to the existing database.

## A visual theme, and getting ready to actually demo this

Everything below is about making the three local apps presentable and
easy to run for someone watching over your shoulder -- none of it changes
any business logic.

- **A warm/friendly visual theme** (`.streamlit/config.toml` + `theme.py`)
  across all three apps, replacing Streamlit's flat default gray/white
  look. Two layers on purpose: `.streamlit/config.toml` sets Streamlit's
  own officially supported theme colors (a teal/coral/cream palette) --
  this part is guaranteed stable across Streamlit versions. `theme.py`
  adds optional extra polish on top (the Nunito font, rounded buttons and
  cards, a small branded header) using Streamlit's internal `data-testid`
  attributes, which aren't a public API -- if a future Streamlit release
  ever changes them, this layer just stops matching and the apps fall
  back to the config.toml colors with no broken functionality either way.
  Swap the hex values in both files for Smartee Spots' real brand colors
  whenever those exist; nothing else needs to change. Verified headless
  with Streamlit's own `AppTest` (no browser needed): all three apps,
  including the dashboard past its login gate with all 10 tabs, render
  with zero exceptions under the new theme.
- **`reset_demo_data.py`** -- wipes `smartee.db` and rebuilds it fresh
  from the workbook (same real `migrate_to_sqlite.migrate()` the app
  itself uses), then seeds a few realistic actions through the real
  `bookings.py` functions (two confirmed bookings, one with logged
  sessions, one cancelled request) so the stickiness report, audit log,
  and tutor portal aren't blank the first time someone opens them. Also
  regenerates one tutor's access code and prints it in plain text, so
  there's a guaranteed-known login for the tutor portal without digging
  through a timestamped export file. Destructive, so it asks for
  confirmation unless run with `--yes`. Verified for real: ran it against
  the actual project, confirmed the seeded bookings/sessions/cancellation
  and audit log entries all look right in the rebuilt database, confirmed
  the printed access code actually logs in, and confirmed declining the
  confirmation prompt leaves the database untouched.
- **`launch_all.py`** -- starts all three apps at once (each on its own
  fixed port: 8501/8502/8503), prints each URL up front, and optionally
  opens all three in a browser tab with `--open`. One Ctrl+C in that
  terminal stops all three together. Verified by actually running it:
  all three Streamlit servers started and bound their ports successfully.
- **`DEMO_SCRIPT.md`** -- a ~10-12 minute walkthrough across all three
  apps for showing this to someone, organized around what each part is
  actually meant to demonstrate (grounded matching, human-confirms-the-
  booking, tutor self-reporting with no hidden data) rather than a flat
  feature list.

## The real tutor roster (16 tutors), per-day hours, and ZIP-code distance

The 30 fictional sample tutors are gone. `data/tutor_workbook.xlsx` now holds
the 16 real Smartee Spots tutors, transcribed from their profile PDFs.
Everything downstream (database, matching, demo data, tests) was rebuilt
around them. The families in `Client Needs` are still fictional demo data.

Real profiles are shaped differently from the sample data, so three things
had to grow -- all deterministic, no LLM involved:

- **Per-day hours.** Real tutors have different hours on different days (one
  is free Monday 10-8 but Tuesday only 11:30-3:30 and 5-7). `Available Times`
  now also accepts `Mon-Tue 6:00 PM-10:00 PM; Wed 12:00 PM-3:00 PM, 5:00 PM-9:00 PM`.
  A request is compared against the hours the tutor actually has on EACH
  requested day -- it can no longer borrow Tuesday's evening for a Monday
  request. The old plain format (`3:00 PM-7:00 PM`) still works exactly as
  before. A blank `Available Times` shows as "More Information Needed"
  rather than a guess (Lupe's profile only says "weekday evenings, limited").
- **ZIP codes and real travel radii.** Profiles give a base ZIP code and a
  stated travel distance ("within 5 / 10 / 20 miles"), not a neighborhood. A
  tutor's `Service Area` can now be one ZIP, several ZIPs/neighborhoods
  (the closest one counts), and the new `Max Drive Miles` column holds the
  stated radius -- read directly, no longer estimated. Families can give a
  neighborhood or a ZIP. Distance uses `zip_coords.py` (generated from an
  open ZIP table, static, no network). It is ZIP-center to ZIP-center, not
  street-level.
- **Level words and more subjects.** "Elementary Math" now counts as Math and
  "Algebra II" as Algebra; subject families were added for music, ESL,
  economics, test prep, engineering, art, chess and more languages.

`get_service_areas` now takes the family's area and answers "do any of our
tutors travel that far?", so Smartee can tell a family up front instead of
discovering a coverage gap after searching.

**Read `TUTOR_DATA_REVIEW.md`.** The profiles don't contain email, phone,
student capacity, grade levels or transportation, so those are blank,
placeholders (capacity 5) or inferences, each listed there for confirmation.

### Home vs. library, closest-first ordering, and "more than 3 strong matches"

- **Session venue is a hard rule.** The intake already asks whether tutoring is
  at the family's home or a library. Each tutor now has a `Session Locations`
  value (`Home, Library` or just `Library`; "Library" means any public venue).
  A tutor who doesn't meet at the family's chosen venue is a **Not a Fit**,
  never "Possible" -- the engine has no way around it unless you edit that
  tutor's setting (workbook column, or the dashboard's "Meets families at").
  Alicia Herrera and Robert LeMoyne are library-only per their profiles.
- **A definite "no" now beats missing information.** Before, a tutor with any
  blank field showed as "More Information Needed" even if something else was a
  clear mismatch. Now a clear mismatch (including venue) always wins.
- **Closest first.** Within the same fit category, tutors are ordered by
  approximate driving distance (in-person/hybrid requests only).
- **Parents only see real candidates, and at most 3.** Tutors who are a clear
  "Not a Fit" are no longer offered to a parent (they're still logged for the
  coordinator). When MORE than 3 tutors are Strong Fits, Smartee tells the
  parent that other strong matches exist, that the 3 shown are the closest
  (only claimed when distance was actually used -- not for Online requests),
  and that a coordinator can go over the rest. With 3 or fewer, it says nothing.
- **The "what's available?" browsing tool follows the same rules.** For
  in-person or hybrid it refuses to run until the family's home/library choice
  is known, then excludes tutors who are full, a clear Not a Fit, or don't meet
  at that venue.
- **Capacity placeholder is 10** per tutor until real numbers are entered; the
  coordinator decides when someone is full.

## Closing the loop on Josh's "find, match, train, curate" philosophy

Two additions specifically aimed at the "train" and "curate" part of that,
not just the "find/match" part the rest of this system already covers:

- **Tutors can see their own track record** in `tutor_portal.py` -- total
  students, average sessions per engagement, and their real stickiness
  rate. Self-awareness is the first step toward improvement; before this,
  a tutor had zero visibility into whether families were actually sticking
  with them.
- **Coaching notes** -- a real log (`coaching_notes` table), not just a
  flag, of coaching conversations over time. A coordinator reviews the
  stickiness report, adds a note after talking to a tutor, and can track
  what's been addressed versus what's still open. Open items show as a
  banner at the top of the coordinator dashboard, same pattern as flagged
  session corrections.

Deliberately NOT built into Smartee, on purpose: background checks (a real
vendor decision, e.g. Checkr, not something to wire into this codebase
blind), compensation strategy (not a code problem), grouped/semi-private
class matching by location (genuinely complex, deserves its own scoping
conversation), and anything touching actual hiring decisions -- Josh was
explicit that AI can't make hiring calls, and that's treated as a hard
boundary here, not just an unbuilt feature.

## What Smartee itself can now do beyond basic intake

- **Check on an existing request** (`get_request_status`) -- a returning
  parent can ask "did you find someone" and get the real booking status,
  looked up by phone or email. Read-only: Smartee can check what a
  coordinator confirmed, never confirm anything itself.
- **Browse before committing** (`browse_tutors`) -- lets a family explore
  who's generally available for a subject/grade/area before locking in a
  specific day/time, showing real tutors with their real schedules instead
  of forcing a guess-and-check loop. Purely exploratory -- creates no
  request and notifies no coordinator.
- **Confirms the full child intake**, not just parent contact info, before
  searching -- the same read-back pattern, now covering grade, subject,
  format, area, and schedule too.
- **Handles a second subject for the same child**, not just a second
  child, as its own explicit path.
- **Mentions real retention data when it exists** -- if a tutor has actual
  logged session history, Smartee can say so ("families have averaged 6
  sessions with her"). Deliberately returns nothing for a brand-new
  booking with zero sessions logged rather than a misleading "0.0 average"
  -- caught and fixed this exact case during testing before it could ever
  reach a real conversation.

## What's intentionally NOT built yet

- **Website embed.** smarteespots.com is a Vite/React app on Supabase.
  This Streamlit UI is for local testing only -- the production version
  will be a Supabase Edge Function (the same `matching_engine.py` and
  `emailer.py` logic, ported to TypeScript) called from a React chat
  widget, once Supabase project access is confirmed.
- **Data access controls / retention.** Right now anyone with access to
  `smartee.db` can read every field, including parent/student contact
  info. The intended design (not yet implemented, since this is still a
  local file, not Supabase): Row Level Security restricting the
  `client_needs` table to an authenticated coordinator role, with manual
  deletion via Supabase's table editor once a request is no longer
  needed. Worth a real legal review before this handles actual families,
  given a minor's name is collected -- what's described above is a
  reasonable starting point, not a compliance guarantee.
- **A shared tutor-booking tracker** (e.g. Google Sheets) a coordinator
  could check for live capacity/availability, updated automatically on
  confirmed bookings -- discussed but not yet designed in detail.


## General areas, per-subject grade limits, clearing venues

- Each tutor has a **General Area** (e.g. "Centennial Hills") that is the only location wording families see; ZIP codes stay internal for distance matching.
- **Subject Grade Limits** (`Math: K-5; Reading: K-12`) narrow a tutor's grades for specific subjects; unlisted subjects use the general grade range.
- In the dashboard's tutor editor, "Meets families at" can be emptied to clear the setting (in-person requests naming a venue then show More Information Needed).
- **Asking about a named tutor:** `check_tutor_fit` lets Smartee look up any single tutor by name for a request (including ones outside the top 3 and "Not a Fit" ones, with the reason). Smartee no longer answers "is X a tutor?" from memory.
- **Seeing every strong tutor:** when more than 3 tutors are a Strong Fit, Smartee shows the closest 3, offers the rest, and `list_all_strong_matches` returns all of them (same order, full or not-a-fit tutors excluded) so the parent can choose any one.
