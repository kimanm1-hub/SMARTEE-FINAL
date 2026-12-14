"""
matching_engine.py

A deterministic, rule-based tutor-matching engine for Smartee Spots.

This module contains ZERO calls to any LLM. It exists specifically so that
fit assessments are computed the same way every time from real data, and
the AI layer (agent.py) can only narrate what this engine found -- never
invent whether a tutor is a good fit.

The rules implemented here follow the "Matching Rules" sheet from the
Smartee Spots tutor workbook:

    Check      | Strong Fit                          | Possible Fit                    | Not a Fit
    -----------|--------------------------------------|----------------------------------|------------------------------
    Subject    | Direct subject alignment              | Related subject area            | No meaningful subject alignment
    Grade      | Client grade within tutor range        | --                               | Outside tutor grade range
    Days       | Tutor covers all requested days        | Tutor covers some requested days | No requested-day overlap
    Times      | At least 60 minutes overlap            | Short overlap (review)          | No time overlap
    Format     | Exact format match, or tutor is Hybrid | Client allows Hybrid, tutor offers one format | Format conflict
    Location   | Same service area, Valley-wide, or online | Coordinator review if flexible | Different in-person service area
    Capacity   | Tutor has remaining capacity            | --                               | Tutor is at capacity
    Venue      | Tutor meets at the family's Home/Library| --                               | Tutor does not meet there

Overall category (this project's own formalization of the workbook's
README definitions, since the workbook itself doesn't specify an exact
algorithm -- only the four category definitions):

    - "Not a Fit" if Subject, Grade, Days, Format, Location, Session
      Venue, or Capacity is a hard "Not a Fit" (Times alone does not force
      an overall "Not a Fit" -- a short overlap is treated as something a
      coordinator can review, per the "Times: short overlap may require
      review" rule). A definite "no" always wins: a tutor who can't meet
      at a family's home is Not a Fit even if some OTHER field of theirs
      (say, their hours) is still blank.
    - "More Information Needed" if nothing is a definite "no" but a
      required field is missing on either side. Missing data is never
      treated as a failure on its own.
    - "Strong Fit" if every check comes back Strong.
    - "Possible Fit" otherwise (core academic fit exists, but something
      logistical needs a coordinator's judgment).

A human coordinator makes the final call in every case. This engine
produces decision support only -- it never confirms a booking or promises
tutor availability.
"""

from dataclasses import dataclass, field
import math
import re

from zip_coords import ZIP_COORDS

STRONG = "Strong Fit"
POSSIBLE = "Possible Fit"
NOT_A_FIT = "Not a Fit"
NEEDS_INFO = "More Information Needed"

SUBJECT_FAMILIES = {
    "math": ["algebra", "geometry", "calculus", "precalc", "pre-calc", "pre-algebra", "math", "statistics",
             "trigonometry", "fractions", "differential equations", "linear algebra"],
    "science": ["biology", "chemistry", "physics", "science", "biotechnology", "life sciences"],
    "engineering": ["engineering", "matlab"],
    "language_arts": ["reading", "writing", "english", "essay", "phonics", "literacy", "literature",
                      "grammar", "language arts"],
    "esl": ["esl", "english language development"],
    "social_studies": ["history", "government", "social studies", "cultural studies"],
    "world_language": ["spanish", "russian", "japanese", "korean", "mandarin"],
    "music": ["piano", "music"],
    "economics": ["economics", "econometrics"],
    "test_prep": ["sat", "test prep", "test preparation"],
    "study_skills": ["study skills"],
    "computer_science": ["computer science"],
    "early_learning": ["early childhood", "early learning", "school readiness", "k readiness"],
    "chess": ["chess"],
    "art": ["art"],
}

# Words that only describe the LEVEL of a subject, not a different subject
# ("Elementary Math" is still Math; "Algebra II" is still Algebra). Stripped
# before comparing a request's subject to a tutor's listed subjects, so a
# tutor who lists "Math" or "Algebra" is a direct match instead of merely
# "related". Deliberately short and literal -- nothing clever.
_LEVEL_WORDS = {"elementary", "general", "intro", "introductory", "basic", "beginner", "advanced"}
_LEVEL_SUFFIX_RE = re.compile(r"\s+(i{1,3}|iv|[1-4])$")


def _canon_subject(token: str) -> str:
    words = [w for w in (token or "").lower().split() if w not in _LEVEL_WORDS]
    text = " ".join(words)
    text = _LEVEL_SUFFIX_RE.sub("", text)
    return text.strip()


DAY_ORDER = ["Mon", "Tue", "Wed", "Thu", "Fri", "Sat", "Sun"]


def _families_for(text: str):
    """Subject families mentioned in `text`. Keywords match at the START of a
    word (so 'precalc' still catches 'Precalculus', but 'art' no longer
    matches inside 'Earth' or 'start')."""
    text = (text or "").lower()
    return {
        family
        for family, keywords in SUBJECT_FAMILIES.items()
        if any(re.search(r"(?<![a-z])" + re.escape(k), text) for k in keywords)
    }


def _split_list(text: str):
    if not text:
        return []
    return [p.strip() for p in re.split(r"[,/]", text) if p.strip()]


def _parse_grade_token(token: str):
    token = token.strip().upper()
    if token == "K":
        return 0
    if token == "COLLEGE":
        return 13
    try:
        return int(token)
    except ValueError:
        return None


def parse_grade_range(text: str):
    """'6-10' -> (6, 10). 'K-5' -> (0, 5). Returns None if unparseable."""
    if not text:
        return None
    parts = text.split("-")
    if len(parts) != 2:
        return None
    lo = _parse_grade_token(parts[0])
    hi = _parse_grade_token(parts[1])
    if lo is None or hi is None:
        return None
    return (lo, hi)


def parse_days(text: str):
    """Handles comma lists ('Mon, Wed, Fri') AND ranges ('Mon-Fri'), plus a
    mix of both ('Mon, Wed-Fri'). Every day not in DAY_ORDER is dropped.

    A range can also wrap past the end of the week (e.g. 'Fri-Mon' meaning
    Fri, Sat, Sun, Mon) -- DAY_ORDER[i:j+1] alone only covers the
    non-wrapping case (i <= j); when i > j, this instead takes from i to
    the end of the week plus from the start of the week through j. Before
    this fix, a wrapping range silently produced NO days at all (a plain
    slice with a start past its end is just empty), which would make a
    tutor who listed e.g. 'Fri-Mon' (meaning Fri, Sat, Sun, Mon) look
    unavailable on every single day instead of available on exactly the
    four they listed."""
    if not text:
        return set()
    result = set()
    for part in text.split(","):
        part = part.strip()
        if not part:
            continue
        if "-" in part:
            start_tok, end_tok = [p.strip()[:3].title() for p in part.split("-", 1)]
            if start_tok in DAY_ORDER and end_tok in DAY_ORDER:
                i, j = DAY_ORDER.index(start_tok), DAY_ORDER.index(end_tok)
                if i <= j:
                    result.update(DAY_ORDER[i : j + 1])
                else:
                    result.update(DAY_ORDER[i:])
                    result.update(DAY_ORDER[: j + 1])
                continue
        result.add(part[:3].title())
    return result


_TIME_RANGE_RE = re.compile(
    r"\s*(\d{1,2}):(\d{2})\s*(AM|PM)\s*-\s*(\d{1,2}):(\d{2})\s*(AM|PM)\s*",
    re.IGNORECASE,
)


def _to_minutes(h, m, ap):
    h = int(h) % 12
    if ap.upper() == "PM":
        h += 12
    return h * 60 + int(m)


def parse_time_range(text: str):
    """'3:00 PM-7:00 PM' -> (minutes_since_midnight_start, end). None if
    unparseable. Kept for backward compatibility / simple single-range
    callers -- parses only the FIRST window if several are given. Prefer
    parse_time_ranges for anything that should see every window a tutor
    or family listed."""
    ranges = parse_time_ranges(text)
    return ranges[0] if ranges else None


def parse_time_ranges(text: str):
    """'9:00 AM-11:00 AM, 3:00 PM-6:00 PM' -> [(540, 660), (900, 1080)].

    A tutor (or, less commonly, a family) can have more than one
    availability window in a day -- a single-range parser would silently
    keep only the first one and drop the rest, which could tell a family
    'Not a Fit' against a tutor who's actually free during their second
    window. Each comma-separated segment is parsed independently and any
    segment that doesn't look like a time range is just skipped (robust
    to a stray comma or note) rather than failing the whole field.
    Returns [] if nothing parseable was found."""
    if not text:
        return []
    ranges = []
    for segment in text.split(","):
        match = _TIME_RANGE_RE.match(segment)
        if not match:
            continue
        h1, m1, ap1, h2, m2, ap2 = match.groups()
        ranges.append((_to_minutes(h1, m1, ap1), _to_minutes(h2, m2, ap2)))
    return ranges


def overlap_minutes(range_a, range_b):
    if not range_a or not range_b:
        return 0
    start = max(range_a[0], range_b[0])
    end = min(range_a[1], range_b[1])
    return max(0, end - start)


def best_overlap_minutes(ranges_a: list, ranges_b: list) -> int:
    """The most overlap between ANY one of ranges_a and ANY one of
    ranges_b -- used so a tutor or family with multiple windows gets
    credit for whichever pairing actually overlaps best, not just the
    first window on each side."""
    if not ranges_a or not ranges_b:
        return 0
    return max(overlap_minutes(a, b) for a in ranges_a for b in ranges_b)


_SCHEDULE_GROUP_RE = re.compile(r"^\s*([A-Za-z][A-Za-z,\-\s]*?)\s+(\d{1,2}:\d{2}.*)$")


def parse_schedule(text: str):
    """Per-day availability.  'Mon-Tue 6:00 PM-10:00 PM; Wed-Sat 12:00 PM-11:59 PM'
    -> {'Mon': [(1080, 1320)], 'Tue': [...], 'Wed': [(720, 1439)], ...}.

    Real tutors rarely have the same hours every day (a tutor might be free
    Mon 10-8 but Tue only 11:30-3:30 and 5-7), and a single list of windows
    applied to every listed day would overstate their availability. Groups
    are separated by ';'. Each group starts with a day list/range (anything
    parse_days accepts) followed by one or more comma-separated windows.

    Returns None when the text is NOT in this per-day format (plain
    '3:00 PM-7:00 PM'-style values keep their original meaning: the same
    windows on every day the tutor lists). A group that can't be parsed is
    skipped rather than failing the whole field."""
    if not text or ";" not in text and not _SCHEDULE_GROUP_RE.match(text):
        return None
    schedule = {}
    for group in text.split(";"):
        match = _SCHEDULE_GROUP_RE.match(group)
        if not match:
            continue
        days = parse_days(match.group(1))
        windows = parse_time_ranges(match.group(2))
        if not days or not windows:
            continue
        for day in days:
            if day in DAY_ORDER:
                schedule.setdefault(day, []).extend(windows)
    return schedule or None


@dataclass
class CheckResult:
    status: str
    detail: str


@dataclass
class MatchResult:
    tutor_id: str
    tutor_name: str
    fit_category: str
    checks: dict = field(default_factory=dict)
    why_fits: str = ""
    concerns: str = ""
    missing_information: str = ""
    availability_notes: str = ""
    location_format_notes: str = ""
    capacity_notes: str = ""
    summary: str = ""
    # Approximate driving miles from the tutor's closest base to the family,
    # for in-person/hybrid requests where both sides could be placed on the
    # map; None otherwise (online, Valley-wide, unplaceable). Used only to
    # order otherwise-equal matches, closest first.
    distance_miles: float | None = None


def check_subject(tutor_subjects: str, need_subject: str) -> CheckResult:
    tutor_list = [_canon_subject(s) for s in _split_list(tutor_subjects)]
    need_tokens = [_canon_subject(t) for t in _split_list(need_subject)]

    if not tutor_list or not need_tokens:
        return CheckResult(NEEDS_INFO, "Subject information is missing on one side.")

    direct = [t for t in need_tokens if t in tutor_list]
    if direct:
        return CheckResult(STRONG, f"Direct subject overlap: {', '.join(direct)}.")

    need_families = _families_for(need_subject)
    tutor_families = _families_for(tutor_subjects)
    shared = need_families & tutor_families
    if shared:
        return CheckResult(POSSIBLE, f"Related subject area ({', '.join(sorted(shared))}), not an exact match.")

    return CheckResult(NOT_A_FIT, "No meaningful subject alignment.")


def parse_subject_grade_limits(text) -> list:
    """'Math: K-5; Reading: K-12' -> [('Math', (0, 5)), ('Reading', (0, 12))].
    Entries that can't be parsed are skipped."""
    out = []
    for part in (text or "").split(";"):
        if ":" not in part:
            continue
        subj, rng = part.split(":", 1)
        parsed = parse_grade_range(rng.strip())
        if subj.strip() and parsed:
            out.append((subj.strip(), rng.strip(), parsed))
    return out


def _grade_range_for_subject(tutor_grade_levels, subject_limits_text, need_subject):
    """(label, (lo, hi)) -- the tutor's general range, unless a per-subject
    limit (e.g. 'Math: K-5') covers the requested subject."""
    best = None
    if need_subject:
        for subj, label, rng in parse_subject_grade_limits(subject_limits_text):
            status = check_subject(subj, need_subject).status
            if status == NOT_A_FIT:
                continue
            rank = 0 if status == STRONG else 1
            if best is None or rank < best[0]:
                best = (rank, f"{subj}: {label}", rng)
    if best:
        return best[1], best[2]
    return tutor_grade_levels, parse_grade_range(tutor_grade_levels)


def check_grade(tutor_grade_levels: str, need_grade: int, subject_limits_text=None, need_subject=None) -> CheckResult:
    tutor_grade_levels, grade_range = _grade_range_for_subject(tutor_grade_levels, subject_limits_text, need_subject)
    if grade_range is None or need_grade is None:
        return CheckResult(NEEDS_INFO, "Grade range information is missing or unparseable.")
    lo, hi = grade_range
    if lo <= need_grade <= hi:
        return CheckResult(STRONG, f"Grade {need_grade} is within the tutor's {tutor_grade_levels} range.")
    if need_grade == lo - 1 or need_grade == hi + 1:
        return CheckResult(
            POSSIBLE,
            f"Grade {need_grade} is just outside the tutor's {tutor_grade_levels} range -- "
            "a coordinator can check whether the tutor is open to making an exception.",
        )
    return CheckResult(NOT_A_FIT, f"Grade {need_grade} is outside the tutor's {tutor_grade_levels} range.")


def check_days(tutor_days: str, need_days: str) -> CheckResult:
    if need_days == "ANY":
        return CheckResult(STRONG, "No day preference given -- any day works.")
    tutor_set = parse_days(tutor_days)
    need_set = parse_days(need_days)
    if not tutor_set or not need_set:
        return CheckResult(NEEDS_INFO, "Availability days are missing on one side.")
    overlap = tutor_set & need_set
    if overlap == need_set:
        return CheckResult(STRONG, f"Available on all requested day(s): {', '.join(sorted(overlap, key=lambda d: DAY_ORDER.index(d) if d in DAY_ORDER else 99))}.")
    if overlap:
        return CheckResult(POSSIBLE, f"Available on some requested days ({', '.join(sorted(overlap))}) but not all ({', '.join(sorted(need_set - overlap))} unmatched).")
    return CheckResult(NOT_A_FIT, "No overlap with the requested day(s).")


def _fmt_minutes(minutes: int) -> str:
    hours, mins = divmod(minutes, 60)
    return f"{hours}h {mins:02d}m" if hours else f"{mins}m"


def check_times(tutor_times: str, need_times: str, need_days: str = "ANY") -> CheckResult:
    if need_times == "ANY":
        return CheckResult(STRONG, "No time preference given -- any time works.")

    need_ranges = parse_time_ranges(need_times)
    schedule = parse_schedule(tutor_times)

    if schedule is not None:
        # Per-day availability: compare the family's window against the hours
        # the tutor actually has on EACH requested day.
        if not need_ranges:
            return CheckResult(NEEDS_INFO, "Time window information is missing or unparseable.")
        wanted_days = [d for d in DAY_ORDER if d in parse_days(need_days)] if need_days not in (None, "", "ANY") else list(DAY_ORDER)
        compared = {d: best_overlap_minutes(schedule[d], need_ranges) for d in wanted_days if d in schedule}
        if not compared:
            return CheckResult(NOT_A_FIT, "Tutor has no listed hours on the requested day(s).")
        good = [d for d, m in compared.items() if m >= 60]
        partial = [d for d, m in compared.items() if 0 < m < 60]
        none = [d for d, m in compared.items() if m == 0]
        if len(good) == len(compared):
            shortest = min(compared.values())
            return CheckResult(STRONG, f"Hours line up on {', '.join(good)} (at least {_fmt_minutes(shortest)} overlap each day).")
        if not good and not partial:
            return CheckResult(NOT_A_FIT, "No time overlap between tutor availability and the requested window on any requested day.")
        parts = []
        if good:
            parts.append(f"works on {', '.join(good)}")
        if partial:
            parts.append(f"only a short overlap on {', '.join(partial)}")
        if none:
            parts.append(f"no overlap on {', '.join(none)}")
        return CheckResult(POSSIBLE, "Timing partly lines up -- " + "; ".join(parts) + ". Worth a quick check with the family.")

    tutor_ranges = parse_time_ranges(tutor_times)
    if not tutor_ranges or not need_ranges:
        return CheckResult(NEEDS_INFO, "Time window information is missing or unparseable.")
    minutes = best_overlap_minutes(tutor_ranges, need_ranges)
    if minutes >= 60:
        return CheckResult(STRONG, f"Time windows overlap by {minutes} minutes.")
    if minutes > 0:
        return CheckResult(POSSIBLE, f"Time windows overlap by only {minutes} minutes -- worth a quick check with the family.")
    return CheckResult(NOT_A_FIT, "No time overlap between tutor availability and the requested window.")


def check_format(tutor_format: str, need_format: str) -> CheckResult:
    if not tutor_format or not need_format:
        return CheckResult(NEEDS_INFO, "Format information is missing on one side.")
    tf, nf = tutor_format.strip().lower(), need_format.strip().lower()
    if tf == nf or tf == "hybrid":
        return CheckResult(STRONG, f"Tutor offers {tutor_format}, matching the requested {need_format} format.")
    if nf == "hybrid":
        return CheckResult(POSSIBLE, f"Client is open to Hybrid; tutor offers {tutor_format} only.")
    return CheckResult(NOT_A_FIT, f"Format conflict: tutor offers {tutor_format}, client requested {need_format}.")



# Approximate neighborhood-centroid coordinates for the named Las Vegas-area
# service areas, used to estimate real drivable miles between a tutor's area
# and a family's area. These are NOT precise addresses -- they're rough
# centers of each named neighborhood, good enough to distinguish "5 minutes
# away" from "on the other side of the valley," not turn-by-turn routing.
# ROAD_DISTANCE_FACTOR corrects straight-line distance toward typical actual
# driving distance in a grid/freeway city (validated against a few known
# real-world Las Vegas commute distances). If real address-level precision
# is ever needed, this is the place to swap in a real geocoding/routing API.
NEIGHBORHOOD_COORDS = {
    "centennial hills": (36.287, -115.263),
    "downtown las vegas": (36.170, -115.140),
    "east las vegas": (36.170, -115.090),
    "enterprise": (36.031, -115.198),
    "green valley": (36.021, -115.091),
    "henderson": (36.030, -115.020),
    "north las vegas": (36.200, -115.135),
    "paradise": (36.090, -115.140),
    "skye canyon": (36.320, -115.270),
    "spring valley": (36.100, -115.250),
    "summerlin": (36.187, -115.296),
}
ROAD_DISTANCE_FACTOR = 1.2


def _haversine_miles(coord_a, coord_b):
    lat1, lon1 = coord_a
    lat2, lon2 = coord_b
    earth_radius_miles = 3958.8
    p1, p2 = math.radians(lat1), math.radians(lat2)
    dp = math.radians(lat2 - lat1)
    dl = math.radians(lon2 - lon1)
    a = math.sin(dp / 2) ** 2 + math.cos(p1) * math.cos(p2) * math.sin(dl / 2) ** 2
    return earth_radius_miles * 2 * math.atan2(math.sqrt(a), math.sqrt(1 - a))


def _points_for(area_text: str):
    """Every location a service-area string refers to, as [(label, (lat, lon))].

    A tutor's service area can be one neighborhood ('Summerlin'), one ZIP
    code ('89149'), or several ZIPs/neighborhoods separated by commas
    (a tutor with more than one base). A family's area is usually one
    neighborhood or ZIP. 'Name (89149)' is accepted too -- the ZIP wins.
    Anything unrecognized is simply skipped."""
    points = []
    for token in (area_text or "").split(","):
        token = token.strip()
        if not token:
            continue
        zip_match = re.search(r"\b(\d{5})\b", token)
        if zip_match and zip_match.group(1) in ZIP_COORDS:
            points.append((zip_match.group(1), ZIP_COORDS[zip_match.group(1)]))
            continue
        coords = NEIGHBORHOOD_COORDS.get(token.lower())
        if coords is not None:
            points.append((token, coords))
    return points


def is_known_area(area_text: str) -> bool:
    """True if the text is a neighborhood we have coordinates for, a Clark
    County ZIP code, or the Valley-wide catch-all."""
    if (area_text or "").strip().lower() == "las vegas valley":
        return True
    return bool(_points_for(area_text))


def nearest_distance(area_a: str, area_b: str):
    """(approx driving miles, label_a, label_b) for the closest pair of
    locations between the two area strings, or None if either side has no
    recognizable location."""
    pts_a, pts_b = _points_for(area_a), _points_for(area_b)
    if not pts_a or not pts_b:
        return None
    best = None
    for label_a, coord_a in pts_a:
        for label_b, coord_b in pts_b:
            miles = round(_haversine_miles(coord_a, coord_b) * ROAD_DISTANCE_FACTOR, 1)
            if best is None or miles < best[0]:
                best = (miles, label_a, label_b)
    return best


def estimate_drive_miles(area_a: str, area_b: str):
    """Returns an approximate driving-mile estimate between two service
    areas (neighborhood names and/or ZIP codes), or None if either isn't
    recognized (e.g. 'Las Vegas Valley', which has no fixed point since it
    means anywhere). If either side lists several locations, the closest
    pair is used."""
    nearest = nearest_distance(area_a, area_b)
    return None if nearest is None else nearest[0]


def check_location(tutor_area: str, need_area: str, tutor_format: str, need_format: str, tutor_max_drive_miles=None, tutor_area_label=None) -> CheckResult:
    # If the family requested Online, geography is never a factor -- doesn't
    # matter what area the tutor lists, the session happens remotely either way.
    if (need_format or "").strip().lower() == "online":
        return CheckResult(STRONG, "Requested format is Online -- location is not a factor.")
    if not tutor_area or not need_area:
        return CheckResult(NEEDS_INFO, "Service area information is missing on one side.")
    if (tutor_format or "").strip().lower() == "online":
        return CheckResult(STRONG, "Location is not a barrier for an online session.")

    ta, na = tutor_area.strip().lower(), need_area.strip().lower()
    shown = tutor_area_label or tutor_area
    if ta == "las vegas valley" or na == "las vegas valley":
        return CheckResult(STRONG, "Tutor offers Valley-wide coverage.")

    if tutor_max_drive_miles is None:
        return CheckResult(NEEDS_INFO, f"Tutor has no commute-distance preference on file to compare {shown} against {need_area}.")

    nearest = nearest_distance(tutor_area, need_area)
    if nearest is None:
        # Unknown/unmapped area name -- fall back to the coarser exact-match check.
        if ta == na:
            return CheckResult(STRONG, f"Both are in {shown}.")
        return CheckResult(NOT_A_FIT, f"Tutor serves {shown}, client is in {need_area} (distance could not be estimated).")

    distance, tutor_label, need_label = nearest
    if tutor_area_label:  # parent-facing text names a general area, never the tutor's ZIP
        tutor_label = tutor_area_label
    if distance <= tutor_max_drive_miles:
        return CheckResult(STRONG, f"About {distance} miles from {tutor_label} to {need_label}, within the tutor's {tutor_max_drive_miles:g}-mile commute range.")
    if distance <= tutor_max_drive_miles * 1.25:
        return CheckResult(
            POSSIBLE,
            f"About {distance} miles from {tutor_label} to {need_label} -- just outside the tutor's usual "
            f"{tutor_max_drive_miles:g}-mile range, a coordinator can check if they'd make an exception.",
        )
    return CheckResult(NOT_A_FIT, f"About {distance} miles from {tutor_label} to {need_label} -- beyond the tutor's {tutor_max_drive_miles:g}-mile commute range.")


def check_capacity(remaining_capacity: int) -> CheckResult:
    if remaining_capacity is None:
        return CheckResult(NEEDS_INFO, "Capacity information is missing.")
    if remaining_capacity > 0:
        return CheckResult(STRONG, f"Tutor has room for about {remaining_capacity} more student(s).")
    return CheckResult(NOT_A_FIT, "Tutor is at capacity with no remaining openings.")


def _venue_tokens(text: str) -> set:
    return {t.strip().lower() for t in (text or "").split(",") if t.strip()}


def check_venue(tutor_session_locations: str, need_session_location: str, need_format: str = "") -> CheckResult:
    """Where the in-person part of a session happens: the family's 'Home' or
    a 'Library' (which stands for any public venue -- library, community
    center). A tutor lists the venues they will meet at, e.g. 'Home, Library'
    or just 'Library'. This is a HARD rule: a tutor who only meets in public
    venues is Not a Fit for a family that wants sessions at home, and
    vice versa. It is never softened to 'Possible' -- changing a tutor's
    venues is a deliberate edit (workbook column 'Session Locations' or the
    dashboard), not something the engine ever works around."""
    if (need_format or "").strip().lower() == "online":
        return CheckResult(STRONG, "Online session -- meeting venue is not a factor.")
    wanted = (need_session_location or "").strip().lower()
    if not wanted:
        return CheckResult(STRONG, "No home/library preference given.")
    allowed = _venue_tokens(tutor_session_locations)
    if not allowed:
        return CheckResult(NEEDS_INFO, "Tutor's accepted session locations (home/library) are not on file.")
    if wanted in allowed:
        return CheckResult(STRONG, f"Tutor meets at a family's {need_session_location.strip().lower()}.")
    offered = " and ".join(sorted(allowed))
    return CheckResult(NOT_A_FIT, f"Family wants sessions at {wanted}, but this tutor only meets at: {offered}.")


def _match_distance(tutor: dict, need: dict):
    """Miles used to put closer tutors first -- only for requests where
    geography matters (not Online, not 'Las Vegas Valley')."""
    if (need.get("format") or "").strip().lower() == "online":
        return None
    nearest = nearest_distance(tutor.get("service_area"), need.get("service_area"))
    return None if nearest is None else nearest[0]


def evaluate_match(tutor: dict, need: dict) -> MatchResult:
    """tutor and need are dict-like rows from the SQLite tables (or equivalent)."""
    checks = {
        "subject": check_subject(tutor["subjects"], need["subject_needed"]),
        "grade": check_grade(tutor["grade_levels"], need["grade_level"], tutor.get("subject_grade_limits"), need["subject_needed"]),
        "days": check_days(tutor["available_days"], need["preferred_days"]),
        "times": check_times(tutor["available_times"], need["preferred_times"], need.get("preferred_days") or "ANY"),
        "format": check_format(tutor["format"], need["format"]),
        "location": check_location(tutor["service_area"], need["service_area"], tutor["format"], need["format"], tutor.get("max_drive_miles"), tutor.get("area_label")),
        "capacity": check_capacity(tutor["remaining_capacity"]),
        "venue": check_venue(tutor.get("session_locations"), need.get("session_location_type"), need.get("format")),
    }

    statuses = {k: v.status for k, v in checks.items()}

    if any(statuses[k] == NOT_A_FIT for k in ("subject", "grade", "days", "format", "location", "capacity", "venue")):
        overall = NOT_A_FIT
    elif NEEDS_INFO in statuses.values():
        overall = NEEDS_INFO
    elif all(s == STRONG for s in statuses.values()):
        overall = STRONG
    else:
        overall = POSSIBLE

    fits = [f"{k.title()}: {v.detail}" for k, v in checks.items() if v.status == STRONG]
    concerns = [f"{k.title()}: {v.detail}" for k, v in checks.items() if v.status in (POSSIBLE, NOT_A_FIT)]
    missing = [f"{k.title()}: {v.detail}" for k, v in checks.items() if v.status == NEEDS_INFO]

    if overall == STRONG:
        summary = f"{tutor['name']} appears to be a strong fit -- subject, grade, schedule, format, location, and capacity all align."
    elif overall == POSSIBLE:
        summary = f"{tutor['name']} may be workable, but one or more details need a coordinator's review before assignment."
    elif overall == NEEDS_INFO:
        summary = f"Not enough information is available to assess {tutor['name']} confidently -- some required fields are missing."
    else:
        summary = f"{tutor['name']} does not currently appear to meet this client's core requirements."

    return MatchResult(
        tutor_id=tutor["tutor_id"],
        tutor_name=tutor["name"],
        fit_category=overall,
        checks=checks,
        why_fits=" ".join(fits) or "No checks came back Strong.",
        concerns=" ".join(concerns) or "No concerns identified from the available data.",
        missing_information=" ".join(missing) or "No critical fields are missing.",
        availability_notes=f"{checks['days'].detail} {checks['times'].detail}",
        location_format_notes=f"{checks['location'].detail} {checks['format'].detail} {checks['venue'].detail}",
        distance_miles=_match_distance(tutor, need),
        capacity_notes=checks["capacity"].detail,
        summary=summary,
    )


def find_matches_for_need(need: dict, tutors: list, active_only: bool = True) -> list:
    """Evaluate every tutor against one client need. Returns results sorted
    Strong Fit > Possible Fit > More Information Needed > Not a Fit,
    and closest first within each category when distance applies."""
    order = {STRONG: 0, POSSIBLE: 1, NEEDS_INFO: 2, NOT_A_FIT: 3}
    results = []
    for tutor in tutors:
        if active_only and (tutor.get("status") or "Active").strip().lower() != "active":
            continue
        results.append(evaluate_match(tutor, need))
    # Fit category first; within a category, closest tutor first (tutors
    # without a usable distance keep their original relative order, after
    # the ones that have one).
    results.sort(key=lambda r: (order[r.fit_category], r.distance_miles is None, r.distance_miles or 0))
    return results


def any_tutor_covers_subject_grade(subject_needed: str, grade_level, tutors: list) -> bool:
    """Ignores format/location/capacity entirely -- just checks whether ANY
    active tutor's subject and grade range could plausibly cover this at
    all, regardless of delivery format. Used to tell a family/coordinator
    whether a gap is format-specific ('no ONLINE options exist, but we do
    teach this subject') or a true subject/grade coverage gap (nobody
    teaches this at all, in any format)."""
    for t in tutors:
        if (t.get("status") or "Active").strip().lower() != "active":
            continue
        if check_subject(t.get("subjects"), subject_needed).status == NOT_A_FIT:
            continue
        if check_grade(t.get("grade_levels"), grade_level, t.get("subject_grade_limits"), subject_needed).status == NOT_A_FIT:
            continue
        return True
    return False


def recruitment_gap_description(need: dict, results: list, tutors: list) -> str | None:
    """If nothing is a Strong Fit, describe the gap in plain language so it
    can inform a job posting. Returns None if a Strong Fit exists."""
    if any(r.fit_category == STRONG for r in results):
        return None
    subject = need.get("subject_needed", "an unspecified subject")
    grade = need.get("grade_level", "an unspecified grade")
    area = need.get("service_area", "an unspecified area")
    fmt = need.get("format", "an unspecified format")

    any_format_note = ""
    if not any_tutor_covers_subject_grade(need.get("subject_needed"), need.get("grade_level"), tutors):
        any_format_note = (
            f" We currently have no tutor who teaches {subject} to grade {grade} students in ANY "
            f"format -- this is a full subject/grade coverage gap, not specific to {fmt}."
        )

    possible = [r for r in results if r.fit_category == POSSIBLE]
    if possible:
        return (
            f"No tutor is a Strong Fit for {subject} at grade {grade} in {area} ({fmt}). "
            f"{len(possible)} tutor(s) are a Possible Fit but need review -- see Concerns for each. "
            f"Consider recruiting a tutor who teaches {subject}, covers grade {grade}, "
            f"works in {area}, and offers {fmt}.{any_format_note}"
        )
    return (
        f"No tutor is a Strong or Possible Fit for {subject} at grade {grade} in {area} ({fmt}). "
        f"This looks like a genuine coverage gap -- consider recruiting a tutor who teaches {subject}, "
        f"covers grade {grade}, works in {area}, and offers {fmt}.{any_format_note}"
    )
