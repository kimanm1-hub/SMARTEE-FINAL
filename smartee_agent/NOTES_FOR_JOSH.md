# Talking points for showing Josh the Smartee Spots AI Coordinator

This is background and explanation to have in your head (or open on a second
screen) -- `DEMO_SCRIPT.md` is the click-through sequence; this is the "why"
behind it, organized so you can answer whatever Josh actually asks instead of
reciting a script.

---

## 1. The one-sentence pitch

Smartee collects a tutoring request from a parent, matches it against real
tutor data using a fixed set of rules (not guesswork), and hands a
coordinator everything they need to confirm it -- but a human always makes
the final call. Nothing about matching, availability, or pricing is left to
the AI's judgment; it narrates facts, it doesn't invent them.

## 2. Why it's built this way (the core architectural decision)

The single idea underneath almost everything here: **the AI proposes, a
human confirms.** Concretely:

- Smartee (the chat) can create a request and suggest matches. It **cannot**
  create a real booking, change a tutor's profile, or delete anything. It can
  only ever read tutor/booking data, plus a narrow set of actions a
  coordinator has explicitly allowed it to do on a parent's behalf (cancel
  their own request, flag their data for deletion) -- and even those are
  logged separately as "Smartee did this for a parent," not blended in with
  what a coordinator did themselves.
- A real booking only exists once a coordinator clicks "Confirm booking" in
  the dashboard. That's not a technical limitation -- it's intentional, so
  the business never has a tutor showing up to a family's house because an
  AI decided that was a good idea.
- Whether a tutor is actually a good fit is computed by a plain,
  deterministic rules engine (`matching_engine.py`) -- the same inputs
  always produce the same answer, every time, with no LLM involved in the
  decision at all. Claude's only job is explaining that result in plain
  English. This matters because it means the matching logic can be tested,
  audited, and trusted the same way any other piece of business software
  can -- it's not a black box you have to just believe.

## 3. How this connects to what Josh actually cares about

Straight from what you've told me Josh wants to see:

- **"Real tutor success is repeat demand, not interview performance."** The
  coordinator dashboard's "Tutor stickiness report" is built around exactly
  this -- it ranks tutors by how many sessions families keep coming back
  for, pulled from real logged sessions, not a one-time rating. This is the
  single most Josh-relevant screen in the whole demo.
- **Tutors self-report their own sessions** (in the Tutor Portal), but every
  entry is tagged with who logged it and nothing is hidden -- a coordinator
  can filter to tutor-reported sessions and spot-check them. That's what
  makes the stickiness numbers trustworthy without requiring a coordinator
  to manually verify every single session.
- **Qualifying candidates / matching tutors to students** -- the matching
  engine already checks subject, grade range, day-by-day hours, format
  (online/in-person/hybrid), real driving distance against each tutor's own
  travel radius, and remaining capacity, each scored Strong/Possible/Not-a-Fit
  with a plain-language reason. This is the scaffolding "AI-assisted
  matching" would sit on top of.
- **It's loaded with the real roster.** The 16 actual Smartee Spots tutors,
  built from their profile PDFs -- real subjects, real hours, real base ZIP
  codes and travel distances. The families, bookings and sessions in the demo
  are fictional. Be upfront that a few fields weren't in the profiles (see
  below), and that building this surfaced exactly where the intake data needs
  tightening -- that's a point in its favor, not against it.
- Nothing here does background checks or AI-assisted training yet -- worth
  being upfront that this is the **intake, matching, and tracking** layer,
  not the full recruitment pipeline Josh has described. It's the part that
  was buildable and testable locally first.

## 4. What's actually been built (grouped, not a changelog)

**Core conversation + matching**
- A real tool-using Claude agent (not a scripted chatbot) that collects a
  request, confirms contact info back to the parent, and calls a
  deterministic matching engine -- never guesses at fit itself.
- Hours that differ by day (one tutor is free Monday 10-8 but Tuesday only
  11:30-3:30 and 5-7), multiple windows in a day, and day-ranges that wrap
  the week are all handled -- a request is checked against the hours a tutor
  really has on the day asked about. Distance comes from the tutor's base ZIP
  code(s) and stated radius (5, 10 or 20 miles), not from a loose "area" label.
  These are the real-world data quirks that are easy to get subtly wrong and
  hard to notice until they cause a bad match.

**Trust and safety**
- A parent can't cancel or edit someone else's request just by guessing or
  stating an ID -- that's verified server-side against what actually
  happened in their own conversation, not just left to the AI to "remember"
  to check.
- A hard cap on how much any one conversation can cost in API calls, plus a
  daily budget across all conversations -- so a stuck or abusive
  conversation can't run up unlimited real cost.
- Every state-changing action (a booking created, a request cancelled, a
  priority changed, an access code regenerated) is written to a real audit
  log with who did it and when -- answerable after the fact, not reliant on
  anyone's memory.

**Operational reliability**
- Automatic daily backups of the database, with staleness detection (if
  backups silently stop happening, the dashboard says so instead of staying
  quiet).
- Email sending retries automatically on a transient failure and queues
  anything that still fails for later, instead of just losing it.
- The database survives all three apps (parent chat, dashboard, tutor
  portal) being used at the same time without locking each other out.

**Three separate apps, one shared source of truth**
- Parent-facing chat, coordinator dashboard, and tutor self-service portal
  are three different surfaces for three different users, all reading and
  writing the same underlying data -- nobody sees more than they should
  (a tutor only ever sees their own students, for instance).

## 5. What this is NOT (say this proactively, don't wait to be asked)

- **Not live on the website.** This runs entirely on your own machine right
  now, on purpose -- you wanted to prove out the matching logic and
  conversation design locally before committing to the real integration
  work.
- **Not the production architecture.** The real smarteespots.com integration
  would be a Supabase Edge Function + a React widget, not this Python/
  Streamlit version -- but the matching rules, the guardrails, and the data
  model all carry over directly. This prototype is where that logic gets
  worked out and tested, not thrown away.
- **Not doing background checks, sourcing, or AI-assisted tutor training**
  yet -- those are further down the recruitment pipeline Josh has described;
  this covers intake, matching, and ongoing tracking.
- **Passwords/access codes are deliberately lightweight** (a single shared
  dashboard password, hashed tutor access codes) -- appropriate for one
  coordinator testing locally, explicitly NOT production-grade auth. Real
  per-person login would come with the Supabase move.

## 6. Questions Josh might actually ask, and how to answer them

**"Is this our real tutor data?"**
The tutors, yes -- all 16, from their profiles. The families, bookings and
sessions are made up for the demo. What the profiles didn't say (email, phone,
how many students each tutor can take, exact grade ranges) is blank or a
labeled placeholder, and `TUTOR_DATA_REVIEW.md` lists every one. Lupe's hours
are deliberately left blank, so she shows "More Information Needed" instead of
a guess -- a good thing to point at if he asks how it handles missing data.

**"How do you know it's not just making up whether a tutor is available?"**
Because it isn't making that call at all -- `matching_engine.py` is plain
Python with zero AI involved. Claude only ever reads the output of that
engine and puts it into sentences. You can point at the code and show there's
no API call anywhere near the fit calculation.

**"What stops it from booking someone without us knowing?"**
It structurally can't -- there's no tool exposed to Claude that writes to the
bookings table. Only the coordinator dashboard can create a real booking.

**"What if a parent asks it something it doesn't know?"**
It's instructed to never answer company-specific questions (fit, pricing,
availability) from its own knowledge -- only from what a tool actually
returns. For anything outside that, it defers to a coordinator rather than
guessing.

**"Could someone abuse the chat to run up our API bill?"**
There are three independent limits: how long one conversation can run, how
long a single message can be, and a hard daily cap on total API calls across
everyone -- all configurable, all checked before spending anything.

**"How far is this from being real?"**
The matching logic, the guardrails, the data model, and the three-app split
are all done and tested (193 automated tests passing). What's left is
porting this from Python/Streamlit into the actual Supabase + React stack
the live site runs on -- a known, scoped engineering task, not a redesign.

## 7. If Josh asks "what's next"

Good, honest answer rather than overselling: the recommended next steps are
(1) decide on the real production architecture handoff (Supabase Edge
Function + React widget), (2) start layering in the recruitment-pipeline
pieces Josh cares about (background checks, candidate qualification,
AI-assisted training) on top of this matching/tracking foundation, and (3)
get real brand colors/design in front of this once it's not just a local
proof of concept anymore.
