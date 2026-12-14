# Demo script -- showing Josh the Smartee Spots AI Coordinator

A ~10-12 minute walkthrough across all three apps, aimed at surfacing what's
actually built (not just "it chats"), without reading off a feature list.
Adjust freely -- this is a guide, not a script to read verbatim.

## Before Josh arrives

1. `python reset_demo_data.py` -- gets a clean, realistic starting state
   (two confirmed bookings with logged sessions, one cancelled request,
   and a known tutor access code). **Note the printed tutor access code**
   -- you'll use it in Part 3. It belongs to the real tutor who has the
   seeded booking (the script prints her name). Every tutor's code is also
   in `DEMO_TUTOR_ACCESS_CODES.txt`. The tutors are real; the families,
   bookings and sessions are made-up demo data -- say so out loud.
2. `python launch_all.py --open` -- starts all three apps and opens them
   in three browser tabs.
3. Make sure `ANTHROPIC_API_KEY` is set (Part 1 needs a real conversation).
   Decide ahead of time whether `SMTP_APP_PASSWORD` is set -- if it is,
   have a real inbox open to show the email actually arriving; if it's
   not, you'll see "saved to the database, email not sent yet" instead,
   which is also fine to show and explain.

## Part 1 -- Smartee itself (the parent-facing chat)

**Point:** this isn't a chatbot that makes things up -- every factual claim
it makes is backed by a real, deterministic lookup against real data.

- Open the chat, let it greet you (notice: it states up front it's an AI,
  not a person, and says what the data's used for -- that's deliberate,
  not an accident of the system prompt).
- Good request to try: an 8th grader who needs **Algebra**, **in-person**,
  ZIP **89135** (Summerlin), Mondays and Wednesdays 4-6 PM. Several tutors
  come back Strong, and one (Matthew) comes back Possible *because his
  Wednesday hours have a gap at 4-6* -- a nice live example of day-by-day
  hours. Also try an Online calculus request, and a reading request for a
  2nd grader downtown to see Lupe come back "More Information Needed"
  (her profile has no exact hours -- the system flags it instead of guessing).
- Point out what happens when many tutors fit: with the Algebra request
  above, Smartee shows the 3 closest Strong Fits and says plainly that more
  strong matches exist and a coordinator can go over them. Then try the same
  request but choosing **Home** instead of Library -- Alicia and Robert
  (library-only per their profiles) never appear, because venue is a hard rule.
- Register a new request as a parent: a made-up kid, a subject, some
  availability that includes **two separate time windows** on purpose
  (e.g. "weekdays, mornings before school or evenings after 6pm") --
  this is a good moment to mention the multi-window matching fix without
  dwelling on it; just note Smartee correctly weighs tutors who are free
  in either window, not just the first one you mention.
- Let it propose a match. Point out: the fit category (Strong/Possible/Not
  a Fit) and the reasoning come from `matching_engine.py`, a plain
  deterministic rules engine -- Claude narrates the result, it never
  invents whether a tutor is actually free or qualified.
- Ask "what's the status of my request from earlier" using the contact
  info you just gave -- shows the identity-gated lookup (it won't tell you
  about someone else's request without your phone/email).
- Optional, if you want to show the guardrail: try pasting a huge wall of
  text -- it gets rejected before ever reaching the API, with a plain
  explanation.

## Part 2 -- Coordinator Dashboard

**Point:** this is where a human stays in control of every real decision --
Smartee can propose, but a person confirms.

- Opens straight to the dashboard (no password set for this local demo --
  worth mentioning that it supports one, with a 5-wrong-attempts lockout,
  and that it's one env var away from being turned on).
- **Pending requests tab:** show the request you just created in the chat
  sitting there waiting, plus the two seeded ones. Confirm a booking for
  the one you just created live -- this is the "propose vs. confirm" split
  in action.
- **Tutor stickiness report:** this is the one Josh will care about most
  -- point out it's ranked by *repeat sessions*, not just whether a tutor
  interviewed well. The two seeded bookings (one with logged sessions)
  give this something real to show instead of all zeros.
- **Audit log tab:** filter by the need_id you just booked -- show the
  real trail (who did what, when), and point out the `actor` column
  distinguishes a coordinator action from something Smartee did on a
  parent's behalf.
- Quickly flash past: Backups tab (automatic daily snapshots), Transcripts
  tab (the exact conversation from Part 1 is sitting there, reviewable).

## Part 3 -- Tutor Portal

**Point:** tutors self-report, but nothing is hidden from the coordinator.

- Open the tutor portal, log in with the access code printed by
  `reset_demo_data.py` (Angelina Karpenok at the time of writing -- the
  script prints whoever it picked, and she has the seeded student).
- Show the tutor's own track record (total students, repeat-session rate)
  -- same "stickiness" idea from Part 2, but from the tutor's side.
- Log a session for one of their active students. Mention: every session
  is tagged with who logged it, and a coordinator can filter to
  tutor-reported entries and spot-check them -- that's what makes letting
  tutors self-report trustworthy instead of risky.

## If there's time / Josh asks "what else"

A few things that don't demo visually but are worth mentioning out loud:
- Everything a coordinator or Smartee changes is audited (who/what/when).
- The database survives concurrent use from all three apps at once
  (WAL mode) and takes itself a backup every day automatically.
- A parent can't cancel or edit someone else's request just by guessing
  an ID -- that's checked server-side, not just asked nicely by the AI.
- All of this runs 100% locally right now -- no cloud dependency, no
  ongoing cost beyond the Claude API calls themselves.

## Closing line

This is the local proof of concept for everything the production version
on smarteespots.com would need to do -- the matching logic, the guardrails,
the human-in-the-loop confirmation flow, and the data model are all here
and tested; porting it to the real site is a known, bounded next step
whenever you're ready for that, not a redesign.
