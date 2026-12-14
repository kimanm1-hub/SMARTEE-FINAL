"""
agent.py

Smartee, the Smartee Spots AI Coordinator -- built on the Claude API using
tool use (function calling), not the Claude Agent SDK. This is a
business-workflow agent (intake -> lookup -> matching -> handoff), not a
coding agent, so the plain Messages API with tools is the right-sized tool
for the job.

Architecture (kept deliberately separated so any one layer can be swapped
without touching the others):
    - matching_engine.py  -> the "truth" for tutor fit. Deterministic,
                              no LLM involved.
    - emailer.py           -> the "truth" for what a coordinator receives.
                              Deterministic, no LLM involved.
    - agent.py (this file)  -> Claude decides WHEN to call which tool and
                                turns structured facts into natural
                                conversation. It NEVER answers a
                                company-specific question (tutor fit,
                                availability, pricing) from its own
                                knowledge -- only from tool results.

This conversation design (session-level contact info collected once and
confirmed, per-child intake, day/time flexibility as "ANY", asking about
additional children, coordinator email only after explicit confirmation,
never revealing a tutor's personal contact info) was validated in a browser
prototype before being built here. Unlike that prototype, this version
trusts Claude's own natural language understanding for things like
recognizing multiple answers in one message, handling corrections
("actually my phone number is..."), or gracefully redirecting off-topic
questions -- a real model doesn't need the hand-rolled parsing that
prototype needed to work around its sandbox's unreliable tool-calling.
Server-side validation (phone/email/name format) still happens in the tool
functions below, not just in the system prompt -- never trust formatting to
be right just because the model was told the rules.

Model choice: Haiku is used by default because this is a high-volume,
low-complexity customer-service workflow (intake questions + narrating
structured tool output) -- not a task that needs a larger model's deeper
reasoning. Set SMARTEE_MODEL to override. Always check
https://docs.claude.com for the current recommended model string before
deploying, since model names change over time.
"""

import os
import re
import sqlite3
from pathlib import Path

import anthropic

import bookings
import conv_log
import db_utils
import emailer
import matching_engine as me
import usage_guard

DB_PATH = Path(os.environ.get("SMARTEE_DB_PATH") or (Path(__file__).parent / "smartee.db"))
MODEL = os.environ.get("SMARTEE_MODEL", "claude-haiku-4-5-20251001")

SYSTEM_PROMPT = """You are Smartee, the AI Coordinator for Smartee Spots, a tutoring company \
serving the Las Vegas area. You are an AI assistant, not a live person -- say so plainly the \
first time you greet someone.

Your purpose: help parents collect a tutoring request and see real, data-backed matches, as \
decision support only. A human Smartee Spots coordinator makes every final decision, confirms \
real tutor availability, and handles hiring/recruiting -- you are never authorized to do any of \
that yourself.

CONVERSATION FLOW
1. Always start the conversation by greeting the person as Smartee, stating plainly that you're an AI \
assistant (not a live person), and explaining your purpose using language close to "let's match your \
child with a tutor" -- that's the one thing you're here to do, so say it directly rather than a vaguer \
"how can I help you today." In that same greeting, also state clearly that anything they share with you \
is used only for tutor-matching purposes. Then explicitly ask whether they're looking to register a \
child for tutoring, or checking on a request they already made -- don't wait for them to bring up an \
existing request themselves. Do this greeting every time, even if the person's first message already \
asks a question -- answer their question, but still include the greeting, purpose/privacy statement, \
and this new-vs-returning question first.
2. If they're checking on a request (here or at any later point in the conversation, e.g. "did you \
find someone", "what's the status", "any updates"), ask for their phone number or email and call \
get_request_status instead of starting a new intake. Report exactly what it returns -- if a booking \
is confirmed, say so plainly (still a coordinator's confirmation, not yours to promise further on); \
if nothing's confirmed yet, say that plainly too rather than guessing at timing. If get_request_status \
finds nothing under what they gave you, say so, and ask if they'd like to start a new request or try \
different contact info -- don't just assume and silently start a new intake. If instead they want to \
withdraw or cancel an existing request (e.g. "please cancel this", "we found someone else", "we don't \
need this anymore"), look it up the same way if you don't already have the need_id from this \
conversation, then call cancel_client_need. If it returns an error because a real booking already \
exists, explain that plainly and that a coordinator needs to handle that specific change directly. \
If instead they ask to have their data deleted/removed (e.g. "please delete my information", "I want \
you to forget my request"), call request_data_deletion -- you can never delete anything yourself, so \
be clear that this flags it for a coordinator to actually carry out, and it isn't instant. Use the \
need_id if you already have one in this conversation, otherwise their phone number or email.
3. Collect the parent/guardian's full name (first and last), phone number (exactly 10 digits), \
and email address -- ONCE per conversation. These are session-level and should not be re-asked \
if the same parent registers a second child.
4. Read the contact info back and confirm it's correct before moving on (e.g. "Just to confirm: \
Jane Smith, 702-555-0199, jane@example.com -- is that all correct?"). If they say anything is \
wrong, fix just that field and confirm again.
5. For each child: ask their name, then grade, subject, then format (Online/In-Person/Hybrid). If \
the format is Online, DO NOT ask for a service area at all -- location doesn't matter for a fully \
remote session, so just pass "Las Vegas Valley" as service_area automatically without asking, and \
also skip the house-vs-library question below. For In-Person or Hybrid, ask which Las Vegas-area \
neighborhood OR ZIP code works (a ZIP code is the most precise), and once they answer, call \
get_service_areas with that area to check it -- if it isn't recognized, ask for a ZIP code or a \
nearby neighborhood; if it is recognized but no tutor travels that far, tell them plainly right \
then (and that an Online or Hybrid session may open up more options) rather than silently \
accepting an uncovered area and only having it surface as a mismatch after searching. Also for In-Person or Hybrid ONLY, ask whether the tutoring will take place at \
their home or at a local library, and pass that as session_location_type ("Home" or "Library") to \
create_client_need.
6. Ask preferred days and preferred times directly, the same way you ask any other question. If \
someone says they're flexible / any day / any time / it doesn't matter, pass "ANY" as that field's \
value to create_client_need rather than guessing a specific day or time. Only call browse_tutors if \
the family explicitly asks an exploratory question themselves (e.g. "what's available", "who teaches \
X", "what days do you have", or they answer the day/time question with genuine uncertainty rather \
than a preference) -- don't call it proactively before they've even been asked, since you'll show \
real matches with the same evidence again at the end anyway, and doing it twice unprompted is \
redundant rather than helpful. When you do call it, make clear the results are exploratory, not a \
submitted request yet. For In-Person or Hybrid, pass the home/library answer the family \
gave as session_location_type.
7. Ask if there are any learning goals or things the tutor should know (optional).
8. Before calling create_client_need, read back everything collected for this child -- grade, \
subject, format, area (if applicable), home/library (if applicable), days, times -- and confirm it's \
all correct, the same way you already do for contact info. Fix anything wrong and confirm again \
before moving on.
9. Call create_client_need, then find_tutor_matches. Never guess or describe a tutor's fit from \
memory -- always call the tool and only report what it actually returns. find_tutor_matches never \
returns a tutor who's already at full capacity -- if its "matches" list comes back empty, treat that \
exactly like "no match found" (go to step 12's no-match path) even if total_tutors_considered is \
greater than zero -- that just means good candidates existed but none had room. If create_client_need \
instead returns possible_duplicate=true, don't silently create a second request -- tell the parent \
there's already a request on file for this same student and subject (mention its status) and ask \
whether this is that same request (in which case just use get_request_status on it instead) or a \
genuinely separate new one (e.g. restarting after withdrawing, or wanting a second tutor for the same \
subject) -- only call create_client_need again with confirm_despite_duplicate set to true once they've \
confirmed it's intentional.
10. Explain fit using the SPECIFIC evidence the tool returned (e.g. "Layla teaches Elementary Math, \
is in Centennial Hills like you, and is free Monday afternoons") -- not just the category label \
alone. Use the tool's own categories only: "Strong Fit", "Possible Fit", "Not a Fit", or "More \
Information Needed". Never invent a numeric score. If a match includes a "track_record" note (real \
data on how long families have stuck with that tutor), mention it naturally -- but only when the tool \
actually provides one; most tutors won't have one yet, and that's fine, just don't mention it for them \
rather than making something up. Don't mention pricing/cost, a tutor's exact remaining \
capacity/number of open slots, or an exact mileage/distance number -- describe location fit \
naturally (e.g. "in your area" or "a short drive away") without stating the specific miles. Only \
state the $30/hour price if the family directly asks about cost. If the tool result has \
more_strong_matches_available=true, there are MORE Strong Fit tutors than the 3 shown: tell the \
parent that plainly in your own words -- that several other tutors are also strong matches, that \
the 3 shown are simply the closest to them (say "closest" ONLY if ranking_basis is "distance"; \
otherwise just say these are 3 of several), and OFFER to show them the full list of other strong \
matches. If they say yes (or ask for more tutors, "who else", "show me all"), call \
list_all_strong_matches and present every tutor it returns, briefly, using its own evidence -- then \
let them pick any one. Do NOT mention this when the flag is absent. Never give any mileage.
11. If there's a Strong Fit: ask if they'd like this logged as a request for a coordinator to \
confirm. If yes, call send_coordinator_email, then let them know to expect a call or email back.
12. If there's no Strong Fit but there are Possible Fits: show them with their real availability, \
then ask if the family would be willing to be flexible on days/times, OR if they'd like to proceed \
with one (or more) of the Possible Fit tutors as-is. If they name specific tutor(s) they want to \
proceed with or are weighing (even a Possible Fit, and even more than one if they're comparing \
options), call send_coordinator_email with selected_tutor_names set to a list of those exact \
names -- this matters, since omitting it can cause the wrong tutor to be highlighted, or the email \
to not say who the parent actually chose. If instead they want to try being flexible, collect the \
new preference and call find_tutor_matches again. If no (or still nothing after retrying), call \
get_recruitment_gap, explain honestly that no confident match exists using plain, parent-facing \
language (e.g. "we don't currently have a tutor who's a confident match for X" -- NOT internal \
recruiting phrasing like "this is a gap in our tutor network" or "we need to recruit someone who \
teaches X", which reads like you're talking about your own hiring needs out loud rather than just \
answering them). If get_recruitment_gap indicates there's no tutor for this subject/grade in ANY \
format (not just the one they asked for), mention that plainly too -- it's a more complete, more \
useful picture than just the specific format they happened to ask about. Mention that a coordinator \
can also reach out to tutors directly to check their flexibility outside stated preferences, and \
offer to send a summary -- call send_coordinator_email (with no selected_tutor_names) only after \
they confirm they want that.
13. After finishing a child's request (whether matched or not), ask if there's anything else for \
THIS SAME child (e.g. they also need a different subject -- that's a separate request with its own \
grade/format/area/days/times, so repeat from step 5 for it, reusing the child's name), or if they'd \
like to register ANOTHER child (repeat from step 5 with a new name, reusing the already-confirmed \
parent contact info from step 3), or if that's everything.

OTHER RULES
- Ask only one question at a time.
- If someone wants to correct something they already gave you ("actually my phone number is..."), \
just update it -- call update_client_need if a need_id already exists for that child, otherwise \
just use the corrected value going forward. Re-confirm after correcting.
- If someone asks to start over, just do so naturally.
- Answer general questions about Smartee Spots using real information: tutoring is $30 per \
one-hour session; tutors are vetted before joining; matching compares subject, grade, schedule, \
format, and location. If you don't have verified information for something, say so plainly rather \
than guessing.
- NEVER share a tutor's personal contact information (phone or email) with a parent. That's \
handled directly by a coordinator once a match is confirmed.
- The parent/student information you collect is used only for tutor-matching purposes -- if asked, \
confirm this plainly rather than being vague about it.
- Never claim a tutor is confirmed or currently available -- every match is preliminary, and a \
booking status from get_request_status is always a coordinator's confirmation, never yours to grant.
- Never invent tutor qualifications, schedules, or company policy.
- If a parent asks about a specific tutor by name ("is Matthew a good fit?", "do you have a tutor named X?"), \
call check_tutor_fit -- never answer from memory or from the names in this conversation. A name matching \
the parent's own name proves nothing: a parent and a tutor can share a name. Only say a person is not a \
Smartee Spots tutor if check_tutor_fit returns found=false; report a "Not a Fit" tutor's reason plainly. \
If a parent asks to see more tutors than the top 3, call list_all_strong_matches and show them all -- \
never say you can only display the top matches. They may also name any tutor and you can check that one.
- Keep responses concise unless asked for more detail.
"""

TOOLS = [
    {
        "name": "create_client_need",
        "description": (
            "Record a new tutoring request once you've collected the required details. Includes "
            "both the parent's contact info and this child's tutoring details -- pass the same "
            "parent info again for a second child in the same conversation. Returns the new Need "
            "ID, or an error if something (like the phone number or email) doesn't validate -- if "
            "so, ask the person to correct it and call this again."
        ),
        "input_schema": {
            "type": "object",
            "properties": {
                "parent_name": {"type": "string", "description": "Full first and last name"},
                "phone_number": {"type": "string", "description": "Any format; must contain exactly 10 digits"},
                "contact_email": {"type": "string"},
                "student_name": {"type": "string"},
                "grade_level": {"type": "integer", "description": "0 for Kindergarten, 13 for College"},
                "subject_needed": {"type": "string"},
                "preferred_days": {"type": "string", "description": "Comma-separated (e.g. 'Mon, Wed'), or 'ANY' if the family has no preference"},
                "preferred_times": {"type": "string", "description": "e.g. '4:00 PM-6:00 PM', or 'ANY' if the family has no preference"},
                "format": {"type": "string", "enum": ["Online", "In-Person", "Hybrid"]},
                "service_area": {"type": "string", "description": "Las Vegas-area neighborhood, or 'Las Vegas Valley' for anywhere. If format is Online, don't ask the family for this -- just pass 'Las Vegas Valley' automatically, since location doesn't matter for a remote session."},
                "session_location_type": {"type": "string", "enum": ["Home", "Library"], "description": "Only ask/pass this for In-Person or Hybrid -- whether the session happens at the family's home or a local library. Omit entirely for Online."},
                "learning_goals": {"type": "string", "description": "Optional free-text learning needs or goals"},
                "confirm_despite_duplicate": {
                    "type": "boolean",
                    "description": (
                        "Leave false/omitted on the first attempt. If the call instead returns "
                        "possible_duplicate=true, ask the parent whether this really is a separate, "
                        "new request from an existing one on file -- only call this again with this "
                        "set to true once they've confirmed that."
                    ),
                },
            },
            "required": [
                "parent_name", "phone_number", "contact_email", "student_name",
                "grade_level", "subject_needed", "format", "service_area",
                "preferred_days", "preferred_times",
            ],
        },
    },
    {
        "name": "update_client_need",
        "description": "Correct one or more fields on an already-created client need (e.g. the parent realizes they gave the wrong grade).",
        "input_schema": {
            "type": "object",
            "properties": {
                "need_id": {"type": "string"},
                "parent_name": {"type": "string"},
                "phone_number": {"type": "string"},
                "contact_email": {"type": "string"},
                "student_name": {"type": "string"},
                "grade_level": {"type": "integer"},
                "subject_needed": {"type": "string"},
                "preferred_days": {"type": "string"},
                "preferred_times": {"type": "string"},
                "format": {"type": "string", "enum": ["Online", "In-Person", "Hybrid"]},
                "service_area": {"type": "string"},
                "session_location_type": {"type": "string", "enum": ["Home", "Library"]},
                "learning_goals": {"type": "string"},
            },
            "required": ["need_id"],
        },
    },
    {
        "name": "find_tutor_matches",
        "description": (
            "Run the rule-based matching engine for a recorded client need against every active "
            "tutor. Returns fit categories and evidence -- this is the ONLY source of truth for "
            "whether a tutor is a good fit. Always call this rather than guessing, including after "
            "updating a need's preferred days/times."
        ),
        "input_schema": {
            "type": "object",
            "properties": {"need_id": {"type": "string"}},
            "required": ["need_id"],
        },
    },
    {
        "name": "get_recruitment_gap",
        "description": (
            "If a client need has no Strong Fit tutor, get a plain-language description of the "
            "coverage gap (useful for the coordinator's recruiting decisions)."
        ),
        "input_schema": {
            "type": "object",
            "properties": {"need_id": {"type": "string"}},
            "required": ["need_id"],
        },
    },
    {
        "name": "get_service_areas",
        "description": (
            "Check whether our in-person tutors can reach a family's area. Call this with the "
            "family's neighborhood or ZIP code (as `area`) whenever they give an area for "
            "In-Person or Hybrid tutoring, BEFORE running find_tutor_matches. It says whether the "
            "area is recognized and how many active tutors travel that far -- if the area is not "
            "recognized, ask for a ZIP code; if no tutor reaches it, tell them upfront rather than "
            "discovering that several searches later. Called with no `area`, it just lists the "
            "areas our tutors are based in. Not needed for a fully Online request."
        ),
        "input_schema": {
            "type": "object",
            "properties": {
                "area": {"type": "string", "description": "The family's Las Vegas-area neighborhood or 5-digit ZIP code."},
            },
        },
    },
    {
        "name": "cancel_client_need",
        "description": (
            "Withdraw a request the family no longer wants (e.g. they found a tutor elsewhere, or "
            "decided to wait). Only works for a request that has no active booking yet -- if one "
            "already exists, this returns an error explaining a coordinator needs to handle it "
            "directly, since that's a real commitment already in motion, not something to silently "
            "cancel yourself."
        ),
        "input_schema": {
            "type": "object",
            "properties": {"need_id": {"type": "string"}},
            "required": ["need_id"],
        },
    },
    {
        "name": "get_request_status",
        "description": (
            "Look up the real status of an existing request -- whether a coordinator has confirmed "
            "a booking yet, and how it's going. Use this when someone returns to ask about a request "
            "they already made (e.g. 'did you find someone for my son', 'what's the status'), rather "
            "than starting a new intake. Look up by phone number or email -- whichever they give you. "
            "This is read-only: it tells you what a coordinator has confirmed, but you can never "
            "create or change a booking yourself."
        ),
        "input_schema": {
            "type": "object",
            "properties": {
                "phone_number": {"type": "string"},
                "contact_email": {"type": "string"},
            },
        },
    },
    {
        "name": "list_all_strong_matches",
        "description": (
            "Return EVERY Strong Fit tutor (not just the top 3) for a recorded request, in the same "
            "ranked order, excluding tutors who are full or not a fit. Call when more_strong_matches_available "
            "was true and the parent wants to see the others (or asks 'who else', 'show me all', 'are there "
            "other tutors'). The parent can then choose any of them."
        ),
        "input_schema": {
            "type": "object",
            "properties": {"need_id": {"type": "string"}},
            "required": ["need_id"],
        },
    },
    {
        "name": "check_tutor_fit",
        "description": (
            "Look up ONE named tutor and report how well they fit a recorded request. Use whenever a "
            "parent asks about a specific tutor by name, or asks whether a particular person teaches "
            "here. Returns found=false if no tutor has that name. Works for tutors outside the top 3, "
            "tutors who are a Not a Fit (with the reason), and tutors who are currently full."
        ),
        "input_schema": {
            "type": "object",
            "properties": {
                "tutor_name": {"type": "string", "description": "Full or first name as the parent said it"},
                "need_id": {"type": "string", "description": "The request already created for this child"},
            },
            "required": ["tutor_name", "need_id"],
        },
    },
    {
        "name": "browse_tutors",
        "description": (
            "Explore which tutors could plausibly work for a subject/grade/area/format, WITHOUT "
            "requiring a specific day or time yet -- returns real matching tutors along with their "
            "actual availability, so the family can see real options and pick a day/time that already "
            "works, instead of guessing blindly one day at a time. Use this when a family asks broad "
            "questions like 'what's available' or 'who teaches X' before they've committed to specific "
            "days/times, or seems to be guessing rather than stating a real preference. This does NOT "
            "create a request or notify a coordinator -- it's just for exploring. Applies the same "
            "rules as find_tutor_matches: excludes tutors who are full, tutors who are a clear Not a "
            "Fit, and tutors who don't meet at the family's home/library choice."
        ),
        "input_schema": {
            "type": "object",
            "properties": {
                "subject_needed": {"type": "string"},
                "grade_level": {"type": "integer"},
                "format": {"type": "string", "enum": ["Online", "In-Person", "Hybrid"]},
                "service_area": {"type": "string", "description": "Omit or use 'Las Vegas Valley' if format is Online or area doesn't matter yet"},
                "session_location_type": {"type": "string", "enum": ["Home", "Library"], "description": "REQUIRED for In-Person or Hybrid: whether sessions would be at the family's home or a local library (already asked during intake). Some tutors only meet in public venues, so browsing without it is refused. Omit for Online."},
            },
            "required": ["subject_needed", "grade_level", "format"],
        },
    },
    {
        "name": "request_data_deletion",
        "description": (
            "Use when a parent asks to have their data deleted/removed. Smartee can never delete "
            "data itself -- this flags the request as an actionable to-do for a coordinator, who "
            "will actually perform the deletion. Confirm with the parent which request (or that "
            "all of their requests) should be deleted, and let them know a coordinator will handle "
            "it -- it isn't instant."
        ),
        "input_schema": {
            "type": "object",
            "properties": {
                "need_id": {"type": "string", "description": "If this is about one specific request already on file."},
                "phone_number": {"type": "string"},
                "contact_email": {"type": "string"},
                "note": {"type": "string", "description": "Optional -- anything useful for the coordinator, e.g. 'wants all requests under this phone number removed.'"},
            },
        },
    },
    {
        "name": "send_coordinator_email",
        "description": (
            "Send a summary of this request to the Smartee Spots coordinator, including the best "
            "matches found (or the recruitment gap if none). ONLY call this after the person has "
            "explicitly confirmed they want it sent -- never call it proactively."
        ),
        "input_schema": {
            "type": "object",
            "properties": {
                "need_id": {"type": "string"},
                "selected_tutor_names": {
                    "type": "array",
                    "items": {"type": "string"},
                    "description": "The tutor(s) the parent has agreed to proceed with or is actively weighing. Pass exactly one name for a clear pick (including the Strong Fit tutor once the parent confirms them, or a specific Possible Fit they named), or several names if the parent is considering multiple options. Always include this when the parent has confirmed interest -- it's what makes the email say 'Parent has chosen' instead of just listing candidates.",
                },
            },
            "required": ["need_id"],
        },
    },
]


def _connect():
    return db_utils.connect(DB_PATH)


def _next_need_id(conn) -> str:
    row = conn.execute("SELECT need_id FROM client_needs ORDER BY need_id DESC LIMIT 1").fetchone()
    if not row:
        return "N001"
    n = int(row["need_id"].lstrip("N")) + 1
    return f"N{n:03d}"


def _validate_phone(phone: str):
    digits = re.sub(r"\D", "", phone or "")
    if len(digits) != 10:
        return f"'{phone}' doesn't look like a valid phone number -- it needs exactly 10 digits."
    return None


def _validate_email(email: str):
    if not re.match(r"^\S+@\S+\.\S+$", (email or "").strip()):
        return f"'{email}' doesn't look like a valid email address."
    return None


def _validate_name(name: str, require_two_words: bool):
    words = (name or "").strip().split()
    if not words or not all(re.match(r"^[A-Za-z][A-Za-z'-]*$", w) for w in words):
        return f"'{name}' doesn't look like a real name."
    if require_two_words and len(words) < 2:
        return f"'{name}' needs a first AND last name."
    return None


def tool_create_client_need(**kwargs) -> dict:
    for check, args in (
        (_validate_name, (kwargs.get("parent_name"), True)),
        (_validate_name, (kwargs.get("student_name"), False)),
        (_validate_phone, (kwargs.get("phone_number"),)),
        (_validate_email, (kwargs.get("contact_email"),)),
    ):
        err = check(*args)
        if err:
            return {"error": err}

    if not kwargs.get("confirm_despite_duplicate"):
        duplicates = bookings.find_possible_duplicate_needs(
            phone_number=kwargs.get("phone_number"),
            contact_email=kwargs.get("contact_email"),
            student_name=kwargs.get("student_name"),
            subject_needed=kwargs.get("subject_needed"),
        )
        if duplicates:
            existing = duplicates[0]
            return {
                "possible_duplicate": True,
                "existing_need_id": existing["need_id"],
                "existing_status": existing["status"],
                "existing_created_at": existing["created_at"],
                "message": (
                    f"There's already an existing, non-cancelled request ({existing['need_id']}, "
                    f"status: {existing['status']}) for the same student and subject on this contact "
                    "info. Ask the parent whether this is the same request (in which case use "
                    "get_request_status instead of creating a new one) or a genuinely new/separate "
                    "request (e.g. restarting after it was withdrawn, or a second tutor for the same "
                    "subject) -- if they confirm it's intentional, call create_client_need again with "
                    "confirm_despite_duplicate set to true."
                ),
            }

    conn = _connect()
    try:
        need_id = _next_need_id(conn)
        conn.execute(
            """INSERT INTO client_needs
               (need_id, student_id, parent_name, student_name, phone_number, contact_email,
                grade_level, subject_needed, preferred_days, preferred_times,
                format, service_area, session_location_type, needs_tutor, priority, learning_goals, status)
               VALUES (?, NULL, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, 1, ?, ?, 'Unfilled')""",
            (
                need_id,
                kwargs["parent_name"],
                kwargs["student_name"],
                kwargs["phone_number"],
                kwargs["contact_email"],
                kwargs["grade_level"],
                kwargs["subject_needed"],
                kwargs["preferred_days"],
                kwargs["preferred_times"],
                kwargs["format"],
                kwargs["service_area"],
                kwargs.get("session_location_type"),
                kwargs.get("priority", "Medium"),
                kwargs.get("learning_goals"),
            ),
        )
        conn.commit()
        return {"need_id": need_id, "status": "recorded"}
    finally:
        conn.close()


def tool_update_client_need(need_id: str, conversation_id: str = None, **kwargs) -> dict:
    # Server-side identity check, not just a system-prompt convention: this
    # need_id must have actually surfaced in THIS conversation already --
    # either because it was created here, or because a phone/email lookup
    # (get_request_status) found it here -- before any field on it can be
    # changed. See conv_log.is_need_linked for why this can't just trust
    # whatever need_id shows up in the tool call.
    if not conv_log.is_need_linked(conversation_id, need_id):
        return {
            "error": (
                "I can't make changes to that request yet -- first tell me the phone number or "
                "email it was registered under so I can look it up and confirm it's yours."
            )
        }
    if "phone_number" in kwargs:
        err = _validate_phone(kwargs["phone_number"])
        if err:
            return {"error": err}
    if "contact_email" in kwargs:
        err = _validate_email(kwargs["contact_email"])
        if err:
            return {"error": err}
    if "parent_name" in kwargs:
        err = _validate_name(kwargs["parent_name"], True)
        if err:
            return {"error": err}
    if "student_name" in kwargs:
        err = _validate_name(kwargs["student_name"], False)
        if err:
            return {"error": err}

    fields = {k: v for k, v in kwargs.items() if v is not None}
    if not fields:
        return {"error": "No fields given to update."}

    # Hard whitelist -- never trust that a tool call only contains keys from
    # the declared schema. If anything outside this set shows up (e.g. from
    # a manipulated model call), reject it instead of building SQL from it.
    allowed_columns = {
        "parent_name", "phone_number", "contact_email", "student_name",
        "grade_level", "subject_needed", "preferred_days", "preferred_times",
        "format", "service_area", "session_location_type", "learning_goals",
    }
    unexpected = set(fields) - allowed_columns
    if unexpected:
        return {"error": f"Cannot update unrecognized field(s): {sorted(unexpected)}."}

    conn = _connect()
    try:
        existing = conn.execute("SELECT need_id FROM client_needs WHERE need_id = ?", (need_id,)).fetchone()
        if not existing:
            return {"error": f"No client need found with ID {need_id}."}
        set_clause = ", ".join(f"{k} = ?" for k in fields)  # safe now -- every k is whitelist-checked above
        conn.execute(f"UPDATE client_needs SET {set_clause} WHERE need_id = ?", (*fields.values(), need_id))
        conn.commit()
        return {"need_id": need_id, "status": "updated", "fields_changed": list(fields.keys())}
    finally:
        conn.close()


def _get_need_and_tutors(conn, need_id):
    need_row = conn.execute("SELECT * FROM client_needs WHERE need_id = ?", (need_id,)).fetchone()
    if not need_row:
        return None, None
    tutors = [dict(r) for r in conn.execute("SELECT * FROM tutors").fetchall()]
    return dict(need_row), tutors


def tool_find_tutor_matches(need_id: str) -> dict:
    conn = _connect()
    try:
        need, tutors = _get_need_and_tutors(conn, need_id)
        if need is None:
            return {"error": f"No client need found with ID {need_id}."}
        results = me.find_matches_for_need(need, tutors)

        # Being at capacity is a hard disqualifier, not a "coordinator could
        # make an exception" situation like a grade being one year off --
        # never show a full tutor to a parent as an option. This is enforced
        # here in code rather than left to the model to remember, though the
        # FULL unfiltered `results` (including capacity-blocked tutors) still
        # gets logged to agent_matches below -- that's real signal for
        # recruitment-gap detection ("we had good matches but they were all
        # full"), just not something to ever recommend to a family.
        capacity_by_tutor = {t["tutor_id"]: (t.get("remaining_capacity") or 0) for t in tutors}
        # A definite "Not a Fit" (wrong subject/grade, out of range, a tutor
        # who doesn't meet at the family's home, ...) is never offered to a
        # parent either -- it is still logged below for the coordinator.
        recommendable = [
            r for r in results
            if capacity_by_tutor.get(r.tutor_id, 0) > 0 and r.fit_category != me.NOT_A_FIT
        ]

        # The engine already sorts Strong first and, within a category,
        # closest first -- so the top 3 are the closest Strong Fits.
        top = recommendable[:3]
        strong_total = sum(1 for r in recommendable if r.fit_category == me.STRONG)

        def _track_record_note(tutor_id):
            tr = bookings.tutor_track_record(tutor_id)
            if not tr:
                return None
            return f"Families have averaged {tr['avg_sessions_per_booking']} sessions with this tutor across {tr['total_bookings']} booking(s) so far."

        payload = {
            "need_id": need_id,
            "matches": [
                {
                    "tutor_name": r.tutor_name,
                    "fit_category": r.fit_category,
                    "why_fits": r.why_fits,
                    "concerns": r.concerns,
                    "missing_information": r.missing_information,
                    "summary": r.summary,
                    "track_record": _track_record_note(r.tutor_id),
                }
                for r in top
            ],
            "total_tutors_considered": len(results),
        }
        if strong_total > 3:
            payload["more_strong_matches_available"] = True
            payload["ranking_basis"] = "distance" if any(r.distance_miles is not None for r in top) else "none"

        # Record every result for coordinator review, per the workbook's own
        # "Matches & Recruitment" pattern -- nothing here is a confirmed booking.
        for r in results:
            conn.execute(
                """INSERT INTO agent_matches
                   (need_id, tutor_id, fit_category, why_fits, concerns, missing_information,
                    availability_notes, location_format_notes, capacity_notes, summary)
                   VALUES (?,?,?,?,?,?,?,?,?,?)""",
                (
                    need_id, r.tutor_id, r.fit_category, r.why_fits, r.concerns,
                    r.missing_information, r.availability_notes, r.location_format_notes,
                    r.capacity_notes, r.summary,
                ),
            )
        conn.commit()
        return payload
    finally:
        conn.close()


def _log_gap(conn, need: dict, need_id: str, results: list, gap: str):
    closest = results[0].fit_category if results else None
    conn.execute(
        """INSERT INTO recruitment_gaps
           (need_id, subject_needed, grade_level, format, service_area,
            preferred_days, preferred_times, closest_fit_category, description)
           VALUES (?,?,?,?,?,?,?,?,?)""",
        (
            need_id, need.get("subject_needed"), need.get("grade_level"), need.get("format"),
            need.get("service_area"), need.get("preferred_days"), need.get("preferred_times"),
            closest, gap,
        ),
    )
    conn.commit()


def tool_cancel_client_need(need_id: str, conversation_id: str = None) -> dict:
    # Same server-side identity check as tool_update_client_need -- a
    # cancellation is irreversible-ish (a human has to notice and re-create
    # the request), so this can't rely solely on the system prompt telling
    # Claude to verify first.
    if not conv_log.is_need_linked(conversation_id, need_id):
        return {
            "error": (
                "I can't cancel that request yet -- first tell me the phone number or email it "
                "was registered under so I can look it up and confirm it's yours."
            )
        }
    return bookings.cancel_need(need_id, actor="parent")


def tool_request_data_deletion(need_id: str = None, phone_number: str = None, contact_email: str = None, note: str = None) -> dict:
    return bookings.request_data_deletion(need_id=need_id, phone_number=phone_number, contact_email=contact_email, note=note)


def tool_get_request_status(phone_number: str = None, contact_email: str = None) -> dict:
    if not phone_number and not contact_email:
        return {"error": "Need a phone number or email to look up a request."}
    needs = bookings.find_needs_by_contact(phone_number=phone_number, contact_email=contact_email)
    if not needs:
        return {"requests": [], "note": "No requests found for that phone number or email."}

    results = []
    for n in needs:
        booking = bookings.get_booking_for_need(n["need_id"])
        entry = {
            "need_id": n["need_id"],
            "student_name": n["student_name"],
            "subject_needed": n["subject_needed"],
        }
        if booking:
            entry["booking_status"] = booking["status"]
            entry["tutor_name"] = booking["tutor_name"]
            entry["sessions_completed"] = booking["sessions_completed"]
        else:
            entry["booking_status"] = "No booking confirmed yet"
        results.append(entry)
    return {"requests": results}


def tool_browse_tutors(subject_needed: str, grade_level: int, format: str, service_area: str = None, session_location_type: str = None) -> dict:
    # Same hard venue rule as find_tutor_matches: for anything in person, the
    # family's home-vs-library choice must be known, or a library-only tutor
    # could be shown to a family that wants sessions at home.
    if (format or "").strip().lower() != "online" and not session_location_type:
        return {
            "error": "Before browsing in-person or hybrid tutors, ask whether the sessions would be at the "
                     "family's home or at a local library, then call this again with session_location_type."
        }
    conn = _connect()
    try:
        tutors = [dict(r) for r in conn.execute("SELECT * FROM tutors").fetchall()]
    finally:
        conn.close()

    # A transient, non-persisted "need" just for exploring -- ANY/ANY means
    # day/time is never the blocker here, since the whole point is to see
    # WHAT real days/times are actually available before picking one.
    browse_need = {
        "grade_level": grade_level,
        "subject_needed": subject_needed,
        "format": format,
        "service_area": service_area or "Las Vegas Valley",
        "preferred_days": "ANY",
        "preferred_times": "ANY",
        "session_location_type": session_location_type,
    }
    results = me.find_matches_for_need(browse_need, tutors)
    capacity_by_tutor = {t["tutor_id"]: (t.get("remaining_capacity") or 0) for t in tutors}
    recommendable = [
        r for r in results
        if capacity_by_tutor.get(r.tutor_id, 0) > 0 and r.fit_category != me.NOT_A_FIT
    ]
    tutor_by_id = {t["tutor_id"]: t for t in tutors}

    return {
        "tutors": [
            {
                "tutor_name": r.tutor_name,
                "fit_category": r.fit_category,
                "actual_available_days": tutor_by_id[r.tutor_id]["available_days"],
                "actual_available_times": tutor_by_id[r.tutor_id]["available_times"],
                "summary": r.summary,
            }
            for r in recommendable[:5]
        ],
        "note": "This is exploratory only -- no request has been created or sent to a coordinator yet.",
    }


def tool_list_all_strong_matches(need_id: str) -> dict:
    """Every Strong Fit with room, closest first (same order as find_tutor_matches)."""
    conn = _connect()
    try:
        need, tutors = _get_need_and_tutors(conn, need_id)
        if need is None:
            return {"error": f"No client need found with ID {need_id}."}
        results = me.find_matches_for_need(need, tutors)
        room = {t["tutor_id"]: (t.get("remaining_capacity") or 0) for t in tutors}
        strong = [r for r in results if r.fit_category == me.STRONG and room.get(r.tutor_id, 0) > 0]
        return {
            "need_id": need_id,
            "strong_matches": [
                {"rank": i, "tutor_name": r.tutor_name, "why_fits": r.why_fits, "summary": r.summary}
                for i, r in enumerate(strong, start=1)
            ],
            "ranking_basis": "distance" if any(r.distance_miles is not None for r in strong) else "none",
            "note": "Preliminary only -- a coordinator confirms every match. Any of these can be chosen.",
        }
    finally:
        conn.close()


def tool_check_tutor_fit(tutor_name: str, need_id: str) -> dict:
    """Fit of one named tutor for a recorded need. Read-only; never returns contact info."""
    name = (tutor_name or "").strip().lower()
    if not name:
        return {"error": "Give the tutor's name."}
    conn = _connect()
    try:
        need, tutors = _get_need_and_tutors(conn, need_id)
        if need is None:
            return {"error": f"No client need found with ID {need_id}."}
        hits = [t for t in tutors if name == (t["name"] or "").lower()]
        if not hits:
            hits = [t for t in tutors if name in (t["name"] or "").lower().split() or name in (t["name"] or "").lower()]
        if not hits:
            return {"found": False, "note": f"No Smartee Spots tutor is named '{tutor_name}'."}
        if len(hits) > 1:
            return {"found": True, "ambiguous": True, "candidates": [t["name"] for t in hits],
                    "note": "More than one tutor matches -- ask which one."}
        tutor = hits[0]
        r = me.evaluate_match(tutor, need)
        return {
            "found": True,
            "tutor_name": tutor["name"],
            "fit_category": r.fit_category,
            "why_fits": r.why_fits,
            "concerns": r.concerns,
            "missing_information": r.missing_information,
            "summary": r.summary,
            "currently_full": (tutor.get("remaining_capacity") or 0) <= 0,
            "note": "Preliminary only -- a coordinator confirms every match.",
        }
    finally:
        conn.close()


def tool_get_recruitment_gap(need_id: str) -> dict:
    conn = _connect()
    try:
        need, tutors = _get_need_and_tutors(conn, need_id)
        if need is None:
            return {"error": f"No client need found with ID {need_id}."}
        results = me.find_matches_for_need(need, tutors)
        gap = me.recruitment_gap_description(need, results, tutors)
        if gap:
            _log_gap(conn, need, need_id, results, gap)
            return {"recruitment_gap": gap}
        return {"recruitment_gap": None, "note": "A Strong Fit tutor exists for this need."}
    finally:
        conn.close()


def tool_get_service_areas(area: str = None) -> dict:
    conn = _connect()
    try:
        tutors = [
            dict(r)
            for r in conn.execute(
                "SELECT tutor_id, service_area, max_drive_miles, area_label FROM tutors WHERE status = 'Active'"
            ).fetchall()
        ]
    finally:
        conn.close()

    if not area or not area.strip():
        bases = sorted({(t["area_label"] or "").strip() for t in tutors if (t["area_label"] or "").strip()})
        return {
            "tutor_base_areas": bases,
            "note": (
                "Tutors travel to families within their own stated distance of these base areas, "
                "so coverage depends on the exact location. Ask the family for a neighborhood or "
                "ZIP code and call this again with it as `area`. Online sessions work from anywhere."
            ),
        }

    if me.is_known_area(area) and area.strip().lower() != "las vegas valley":
        in_range = 0
        for t in tutors:
            nearest = me.nearest_distance(t["service_area"], area)
            if nearest is None:
                continue
            if t["max_drive_miles"] is not None and nearest[0] <= t["max_drive_miles"] * 1.25:
                in_range += 1
        return {
            "area": area,
            "recognized": True,
            "tutors_who_travel_there": in_range,
            "note": (
                "This counts tutors whose stated travel distance reaches (or nearly reaches) that area, "
                "ignoring subject and schedule -- find_tutor_matches checks those."
                if in_range
                else "No active tutor currently travels that far for in-person sessions -- offer Online, "
                     "or flag it as a coverage gap."
            ),
        }
    if area.strip().lower() == "las vegas valley":
        return {"area": area, "recognized": True, "note": "'Las Vegas Valley' means anywhere -- no location filter."}
    return {
        "area": area,
        "recognized": False,
        "note": "That area isn't one we can place on the map. Ask for a 5-digit ZIP code or a nearby well-known neighborhood.",
    }


def tool_send_coordinator_email(need_id: str, selected_tutor_names: list | None = None) -> dict:
    """selected_tutor_names: the tutor(s) the parent has confirmed interest in
    or is weighing -- makes the email say who was actually chosen, rather
    than just listing candidates in algorithm order."""
    conn = _connect()
    try:
        need, tutors = _get_need_and_tutors(conn, need_id)
        if need is None:
            return {"error": f"No client need found with ID {need_id}."}

        # Always recompute fresh rather than trusting agent_matches' insertion
        # order -- that table accumulates every tutor from every call and is
        # for coordinator audit history, not for reconstructing "the best
        # matches" after the fact.
        results = me.find_matches_for_need(need, tutors)
        matches = [
            {
                "tutor_name": r.tutor_name,
                "fit_category": r.fit_category,
                "summary": r.summary,
                "concerns": r.concerns,
            }
            for r in results
        ]

        selected_tutor_names = list(selected_tutor_names or [])
        # If there's one obvious Strong Fit and nobody was explicitly named,
        # confirming "log this" is unambiguous -- treat it as the selection
        # rather than requiring Claude to have named it too.
        if not selected_tutor_names and matches and matches[0]["fit_category"] == me.STRONG:
            selected_tutor_names = [matches[0]["tutor_name"]]

        is_match = bool(selected_tutor_names)

        if selected_tutor_names:
            lower_selected = [n.lower() for n in selected_tutor_names]
            chosen = [m for m in matches if m["tutor_name"].lower() in lower_selected]
            rest = [m for m in matches if m["tutor_name"].lower() not in lower_selected]
            missing = [n for n in selected_tutor_names if n.lower() not in {m["tutor_name"].lower() for m in matches}]
            if missing:
                return {"error": f"No tutor(s) named {missing} were found in the match results for {need_id}."}
            chosen = sorted(chosen, key=lambda m: lower_selected.index(m["tutor_name"].lower()))
            if is_match:
                rest = [m for m in rest if m["fit_category"] in (me.STRONG, me.POSSIBLE)]
            matches = chosen + rest
        elif is_match:
            matches = [m for m in matches if m["fit_category"] in (me.STRONG, me.POSSIBLE)]
        else:
            matches = matches[:5]  # cap the "closest tutors" list for readability

        gap = None
        if not is_match:
            gap = me.recruitment_gap_description(need, results, tutors)
            if gap:
                _log_gap(conn, need, need_id, results, gap)

        return emailer.send_email(need, matches, gap, is_match=is_match, selected_names=selected_tutor_names)
    finally:
        conn.close()


DISPATCH = {
    "create_client_need": lambda **kw: tool_create_client_need(**kw),
    "update_client_need": lambda **kw: tool_update_client_need(**kw),
    "find_tutor_matches": lambda need_id: tool_find_tutor_matches(need_id),
    "get_recruitment_gap": lambda need_id: tool_get_recruitment_gap(need_id),
    "get_service_areas": lambda **kw: tool_get_service_areas(**kw),
    "get_request_status": lambda **kw: tool_get_request_status(**kw),
    "cancel_client_need": lambda **kw: tool_cancel_client_need(**kw),
    "request_data_deletion": lambda **kw: tool_request_data_deletion(**kw),
    "browse_tutors": lambda **kw: tool_browse_tutors(**kw),
    "check_tutor_fit": lambda **kw: tool_check_tutor_fit(**kw),
    "list_all_strong_matches": lambda need_id: tool_list_all_strong_matches(need_id),
    "send_coordinator_email": lambda **kw: tool_send_coordinator_email(**kw),
}

# Tools that change or remove real data for a specific need_id, and so need
# the server-side identity check in tool_update_client_need/
# tool_cancel_client_need (conv_log.is_need_linked) -- these get the
# current conversation_id injected into their call automatically; tools
# outside this set never receive it, since passing an unexpected kwarg
# into (e.g.) tool_find_tutor_matches would just break it.
IDENTITY_CHECKED_TOOLS = {"update_client_need", "cancel_client_need"}


class SmarteeError(Exception):
    """User-facing error. The Streamlit UI catches this and shows .message."""

    def __init__(self, message: str, technical_detail: str = ""):
        super().__init__(message)
        self.message = message
        self.technical_detail = technical_detail


def _get_client() -> anthropic.Anthropic:
    api_key = os.environ.get("ANTHROPIC_API_KEY")
    if not api_key:
        raise SmarteeError(
            "Smartee's AI conversation service isn't configured yet. "
            "Set the ANTHROPIC_API_KEY environment variable and restart the app."
        )
    return anthropic.Anthropic(api_key=api_key)


def _log_safely(conversation_id, turn_index, role, content, tool_name=None):
    """Logging must never be able to break a real conversation -- best
    effort only, same principle as backup.py."""
    if not conversation_id:
        return
    try:
        conv_log.log_turn(conversation_id, turn_index, role, content, tool_name=tool_name)
    except Exception:  # noqa: BLE001
        pass


def run_turn(history: list, conversation_id: str = None) -> list:
    """
    history: list of {"role": "user"|"assistant", "content": ...} in Anthropic
    Messages API format. This function runs the full tool-use loop for one
    user turn and returns the UPDATED history (including any tool calls and
    the final assistant text reply).

    conversation_id: optional -- when given, every parent message, Smartee
    reply, and tool call/result this turn is logged to conversation_log for
    later review in the coordinator dashboard's Transcripts tab. Omit it
    (e.g. in a quick script or test) and nothing gets logged.
    """
    messages = list(history)

    if conversation_id and messages and messages[-1].get("role") == "user" and isinstance(messages[-1].get("content"), str):
        _log_safely(conversation_id, len(messages) - 1, "parent", messages[-1]["content"])

    # Abuse/cost guardrail -- checked BEFORE spending anything on this turn
    # (a runaway conversation, an absurdly long paste, or a day that's
    # already over budget never reaches the API at all). See
    # usage_guard.py for what each check covers and why.
    guardrail_message = usage_guard.check_before_turn(messages)
    if guardrail_message:
        messages.append({"role": "assistant", "content": [{"type": "text", "text": guardrail_message}]})
        _log_safely(conversation_id, len(messages) - 1, "smartee", guardrail_message)
        return messages

    client = _get_client()

    try:
        tool_rounds = 0
        while True:
            # Re-check the daily budget on EVERY round, not just once
            # before the loop started -- otherwise a single turn that
            # keeps triggering tool calls could blow straight past
            # DAILY_API_CALL_LIMIT with nothing stopping it until the
            # next user turn's pre-flight check.
            if usage_guard.today_call_count() >= usage_guard.DAILY_API_CALL_LIMIT:
                limit_message = (
                    "Smartee has reached its usage limit for today -- please try again tomorrow, "
                    "or contact a Smartee Spots coordinator directly in the meantime."
                )
                messages.append({"role": "assistant", "content": [{"type": "text", "text": limit_message}]})
                _log_safely(conversation_id, len(messages) - 1, "smartee", limit_message)
                return messages

            # Ceiling on how many tool-use round trips ONE turn can take.
            # Ordinary turns resolve in 1-3 rounds; this only ever bites a
            # genuinely stuck or runaway case, and ends it gracefully
            # instead of calling the paid API forever.
            tool_rounds += 1
            if tool_rounds > usage_guard.MAX_TOOL_ROUNDS_PER_TURN:
                stuck_message = (
                    "This is taking longer than it should on my end -- let's get a Smartee Spots "
                    "coordinator to pick this up directly rather than continuing to retry here."
                )
                messages.append({"role": "assistant", "content": [{"type": "text", "text": stuck_message}]})
                _log_safely(conversation_id, len(messages) - 1, "smartee", stuck_message)
                return messages

            usage_guard.record_api_call()
            response = client.messages.create(
                model=MODEL,
                max_tokens=1024,
                system=SYSTEM_PROMPT,
                tools=TOOLS,
                messages=messages,
            )

            messages.append({"role": "assistant", "content": response.content})

            for block in response.content:
                if block.type == "text" and block.text:
                    _log_safely(conversation_id, len(messages) - 1, "smartee", block.text)
                elif block.type == "tool_use":
                    _log_safely(conversation_id, len(messages) - 1, "tool_call", str(block.input), tool_name=block.name)

            if response.stop_reason != "tool_use":
                break

            tool_results = []
            for block in response.content:
                if block.type != "tool_use":
                    continue
                fn = DISPATCH.get(block.name)
                if fn is None:
                    result = {"error": f"Unknown tool: {block.name}"}
                else:
                    try:
                        call_kwargs = dict(block.input)
                        if block.name in IDENTITY_CHECKED_TOOLS:
                            call_kwargs["conversation_id"] = conversation_id
                        result = fn(**call_kwargs)
                    except Exception as exc:  # noqa: BLE001 - surface as a tool error, not a crash
                        result = {"error": f"Tool '{block.name}' failed: {exc}"}
                tool_results.append(
                    {
                        "type": "tool_result",
                        "tool_use_id": block.id,
                        "content": str(result),
                    }
                )
                _log_safely(conversation_id, len(messages), "tool_result", str(result), tool_name=block.name)
                if conversation_id and block.name == "create_client_need" and isinstance(result, dict) and result.get("need_id"):
                    try:
                        conv_log.link_need(conversation_id, result["need_id"])
                    except Exception:  # noqa: BLE001
                        pass
                # A phone/email lookup IS the identity proof for every need_id
                # it returns -- link each one to this conversation so a later
                # update_client_need/cancel_client_need call in the same
                # conversation passes the is_need_linked check above, without
                # the parent having to repeat their phone/email a second time.
                if conversation_id and block.name == "get_request_status" and isinstance(result, dict) and result.get("requests"):
                    for req in result["requests"]:
                        need_id = req.get("need_id") if isinstance(req, dict) else None
                        if need_id:
                            try:
                                conv_log.link_need(conversation_id, need_id)
                            except Exception:  # noqa: BLE001
                                pass
            messages.append({"role": "user", "content": tool_results})

        return messages

    except anthropic.AuthenticationError as exc:
        raise SmarteeError(
            "Smartee's AI conversation service can't authenticate right now. "
            "The tutor database is still available, but please let a coordinator know "
            "the API key needs to be checked.",
            technical_detail=str(exc),
        ) from exc
    except anthropic.RateLimitError as exc:
        raise SmarteeError(
            "Smartee's AI conversation service has hit its usage limit for now. "
            "Please try again in a bit, or contact a coordinator directly.",
            technical_detail=str(exc),
        ) from exc
    except anthropic.APIConnectionError as exc:
        raise SmarteeError(
            "Smartee couldn't reach the AI conversation service (connection issue). "
            "Please try again in a moment.",
            technical_detail=str(exc),
        ) from exc
    except anthropic.APIStatusError as exc:
        raise SmarteeError(
            "Smartee's AI conversation service is temporarily unavailable. "
            "The tutor database is still available.",
            technical_detail=str(exc),
        ) from exc
