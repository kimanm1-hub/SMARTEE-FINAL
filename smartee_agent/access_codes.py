"""
access_codes.py

Shared hashing logic for tutor portal access codes, used by both
migrate_to_sqlite.py (when generating a tutor's first code) and
bookings.py (when generating a replacement code, and when verifying a
code someone typed into the tutor portal).

Access codes are a shared-secret login, not a full password system, but
there's no reason to store them in plaintext -- if smartee.db is ever
copied, backed up, or otherwise ends up somewhere less controlled, a
plaintext access_code column would hand over every tutor's login
directly. A salted hash means the database alone isn't enough to log in
as a tutor.

Trade-off this creates: once a code is hashed, NOBODY -- not even this
app -- can show it again. It can only be reissued (regenerate), which
invalidates the old one. That's the standard trade-off for any real
credential and is treated as such here.
"""

import hashlib
import secrets

CODE_ALPHABET = "ABCDEFGHJKLMNPQRSTUVWXYZ23456789"  # no 0/O/1/I -- easy to read aloud


def generate_code() -> str:
    return "".join(secrets.choice(CODE_ALPHABET) for _ in range(6))


def generate_salt() -> str:
    return secrets.token_hex(16)


def hash_code(code: str, salt: str) -> str:
    normalized = (code or "").strip().upper()
    return hashlib.sha256((salt + normalized).encode("utf-8")).hexdigest()


def generate_hashed_code() -> dict:
    """Returns a fresh plaintext code alongside its hash+salt -- the
    plaintext is only ever returned at the moment of generation, to be
    shown once and then discarded by the caller."""
    code = generate_code()
    salt = generate_salt()
    return {"code": code, "hash": hash_code(code, salt), "salt": salt}
