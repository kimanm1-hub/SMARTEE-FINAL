# Tutor data review -- what's from the profiles vs. what needs your confirmation

The workbook's `Tutors` sheet holds the 16 real tutors, built from their profile
PDFs. Anything copied straight from a profile is "as stated". Everything below is
either **missing from the profiles** (so blank or a placeholder) or **my
inference** -- please confirm or correct each, then edit the row in
`data/tutor_workbook.xlsx` and run `python migrate_to_sqlite.py`.

## Missing from every profile (same for all 16)

| Field | What's in the workbook now | Effect |
|---|---|---|
| Email, Phone | Blank | Nothing in the app uses tutor contact info yet. Fill in before tutors get any notifications. |
| Max students (capacity) | **10 for everyone (placeholder)**, 0 current | The coordinator (Meg) decides when a tutor is full; change a tutor's number any time in the dashboard. |
| Transportation | "Yes" for everyone | Inferred from each tutor offering in-person within a stated distance. |
| Format | "Hybrid" for everyone | Every profile offers both in-person and remote. |

## Inferred -- grade levels (the profiles don't state a range)

| Tutor | Grades used | Based on |
|---|---|---|
| Sophia Salinas | K-12 | Her tutoring says "Pre-K and Elementary", but her market note says K-12 -- set to K-12 at your request |
| Alicia Herrera | K-College | "Pre-K readiness to college-level" |
| Matthew Kimani | K-12 | Math to Algebra 2 / calculus; says he loves elementary + middle |
| Angelina Karpenok | K-12 | "across grade levels"; Algebra I-II, SAT prep |
| Madison Rivera | K-5 | Pre-K teaching assistant, reading/writing/math/art -- **least certain** |
| Jonathan Chavez | 6-College | "middle and high school" + calculus III / linear algebra |
| Brady Crouch | 6-College | "middle school through college-level" |
| An Do | K-8 | "elementary and middle school" |
| Meitong Wu | 9-College | Statistics "introductory through college" -- **inferred** |
| Josh Quinlan | 3-12 | "fractions to calculus" -- **inferred** |
| Lupe Aparicio | K-5 | "bilingual pre-K through fifth grade" |
| Jenny Han | K-College | Stated explicitly |
| Lauren Pate | K-College | "K-12 and college-level" |
| Dylan Camacho | 6-12 | "middle and high school students" |
| Christina Pace | K-5 | "Pre-K through elementary" |
| Robert LeMoyne | 6-College | "middle school to university level" |

The engine only knows a single range per tutor, and "Pre-K" is treated as K.

## Needs a decision or a question to the tutor

- **Lupe Aparicio -- hours are blank on purpose.** Her profile only says "weekday
  evenings (limited availability)" and "Saturdays (select hours)". Rather than
  guess, her matches show "More Information Needed". Get exact hours, then fill
  `Available Times` (e.g. `Mon-Fri 5:00 PM-8:00 PM; Sat 9:00 AM-12:00 PM`).
  She also gave no ZIP code ("Downtown Las Vegas, within 15-20 minutes"), so the
  app uses downtown Las Vegas with a 10-mile radius.
- **Christina Pace -- no ZIP code** (just "Henderson"), so the Henderson area
  center is used. She prefers remote.
- **"All hours / any time / all day" taken literally** as 12:00 AM-11:59 PM:
  Madison (every day), Brady (Mon-Sat), Robert (every day), Josh and Dylan
  (weekends). Sophia is "after 4 PM" with no end, so 4:00 PM-11:59 PM. A tutor
  who really means "daytime only" would currently look more available than they
  are -- tighten these if so.
- **"20+ miles"** appears in four profiles (Matthew, Jonathan, Josh, Christina) and
  is entered as 20. The rest state an exact radius (5, 10 or 20). Distance is
  measured from the tutor's base ZIP(s); for multi-ZIP tutors (Madison 30 ZIPs,
  Jenny 17, Meitong 5, Jonathan 2) the *closest* listed ZIP counts.
- **Where sessions happen (Home / Library) is now a hard rule.** Each tutor has a
  "Session Locations" setting. Everyone is "Home, Library" **except Alicia Herrera and
  Robert LeMoyne, whose profiles list libraries / community centers only (no student
  homes)** -- they can never be matched to a family that wants sessions at home.
  "Library" stands for any public venue. Change it per tutor in the dashboard
  (Tutors tab, "Meets families at") or the workbook column.
- **Name used:** "Lupe Aparicio" (your list), full name Guadalupe Tovar Aparicio.
  "Josh Quinlan" is the tutor, not the Josh you're presenting to.
- **Subjects** were normalized into the words families actually ask for (e.g.
  "Math (all levels up to Algebra 2)" -> Math, Algebra; Dylan's Chemistry comes
  from his intro script, not his specialization list). Check each row's list.

## General areas (shown to families instead of ZIP codes)

Families are told a neighborhood-level "General Area", never a tutor's ZIP code.
ZIPs stay in the `Service Area` column and are used only for distance matching.
Edit either in the workbook (`General Area`) or the dashboard (Manage tutor availability).

| Tutor | General area shown |
|---|---|
| Sophia Salinas | Southeast Las Vegas |
| Alicia Herrera | East Las Vegas / Paradise |
| Matthew Kimani | Centennial Hills |
| Angelina Karpenok | Central Las Vegas |
| Madison Rivera | Valley-wide |
| Jonathan Chavez | North Las Vegas & UNLV area |
| Brady Crouch | Skye Canyon / Northwest Las Vegas |
| An Do | Spring Valley |
| Meitong Wu | West Las Vegas (Spring Valley / Summerlin) |
| Josh Quinlan | Southwest Las Vegas (Enterprise) |
| Lupe Aparicio | Downtown Las Vegas |
| Jenny Han | West, Southwest & Summerlin |
| Lauren Pate | Northwest Las Vegas |
| Dylan Camacho | Centennial Hills |
| Christina Pace | Henderson |
| Robert LeMoyne | Henderson (Green Valley) |

## Per-subject grade limits

A tutor can have narrower grades for specific subjects (workbook column
`Subject Grade Limits`, e.g. `Math: K-5; Science: K-8`). Currently only Sophia:
Math, Early Childhood Academics, School Readiness and Communication Skills are
K-5; Reading and Literacy stay K-12. Change or remove in the dashboard.

## Demo data

The 24 client requests, their student IDs, and the two seeded bookings and
logged sessions are **fictional demo data**. Only the tutors are real. The seeded
bookings pair demo families with real tutors chosen by the matching engine, so
tutor names will show up in the stickiness report and audit log -- worth a
sentence when you present.
