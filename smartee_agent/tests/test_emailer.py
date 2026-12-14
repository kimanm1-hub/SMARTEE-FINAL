"""
Tests for emailer.py's retry-then-queue behavior: a transient send failure
should retry automatically, a non-retryable failure should fail fast, and
exhausting retries should land the email in failed_emails rather than just
losing it -- then retry_failed_emails() should be able to resend it later.

These never touch a real SMTP server: _attempt_send is monkeypatched to
raise whatever exception the test wants.
"""

import smtplib

import pytest


def test_send_without_configured_password_reports_error_and_does_not_queue(emailer_mod, db, monkeypatch):
    monkeypatch.setattr(emailer_mod, "SMTP_APP_PASSWORD", None)
    result = emailer_mod._send("subject", "body")
    assert "error" in result
    assert emailer_mod.unresolved_failed_emails() == []


def test_transient_failure_retries_then_succeeds(emailer_mod, db, monkeypatch):
    calls = {"count": 0}

    def flaky_send(recipient, subject, body):
        calls["count"] += 1
        if calls["count"] < 2:
            raise smtplib.SMTPServerDisconnected("connection dropped")
        return None  # succeeds on the second attempt

    monkeypatch.setattr(emailer_mod, "SMTP_APP_PASSWORD", "fake-password-for-test")
    monkeypatch.setattr(emailer_mod, "_attempt_send", flaky_send)

    result = emailer_mod._send("subject", "body")
    assert result["status"] == "sent"
    assert calls["count"] == 2
    assert emailer_mod.unresolved_failed_emails() == []


def test_transient_failure_exhausting_retries_is_queued(emailer_mod, db, monkeypatch):
    def always_fails(recipient, subject, body):
        raise smtplib.SMTPServerDisconnected("still down")

    monkeypatch.setattr(emailer_mod, "SMTP_APP_PASSWORD", "fake-password-for-test")
    monkeypatch.setattr(emailer_mod, "_attempt_send", always_fails)

    result = emailer_mod._send("a subject", "a body", to_address="parent@example.com")
    assert "error" in result

    queued = emailer_mod.unresolved_failed_emails()
    assert len(queued) == 1
    assert queued[0]["recipient"] == "parent@example.com"
    assert queued[0]["subject"] == "a subject"
    assert queued[0]["resolved"] == 0


def test_non_retryable_failure_fails_immediately_without_retrying(emailer_mod, db, monkeypatch):
    calls = {"count": 0}

    def bad_credentials(recipient, subject, body):
        calls["count"] += 1
        raise smtplib.SMTPAuthenticationError(535, b"bad credentials")

    monkeypatch.setattr(emailer_mod, "SMTP_APP_PASSWORD", "fake-password-for-test")
    monkeypatch.setattr(emailer_mod, "_attempt_send", bad_credentials)

    result = emailer_mod._send("subject", "body")
    assert "error" in result
    assert calls["count"] == 1  # no retries for a non-retryable exception
    assert len(emailer_mod.unresolved_failed_emails()) == 1


def test_retry_failed_emails_resends_and_marks_resolved(emailer_mod, db, monkeypatch):
    def always_fails(recipient, subject, body):
        raise smtplib.SMTPServerDisconnected("down")

    monkeypatch.setattr(emailer_mod, "SMTP_APP_PASSWORD", "fake-password-for-test")
    monkeypatch.setattr(emailer_mod, "_attempt_send", always_fails)
    emailer_mod._send("subject", "body", to_address="parent@example.com")
    assert len(emailer_mod.unresolved_failed_emails()) == 1

    def now_succeeds(recipient, subject, body):
        return None

    monkeypatch.setattr(emailer_mod, "_attempt_send", now_succeeds)
    summary = emailer_mod.retry_failed_emails()
    assert summary == {"sent": 1, "still_failing": 0}
    assert emailer_mod.unresolved_failed_emails() == []


def test_retry_failed_emails_leaves_still_failing_ones_queued(emailer_mod, db, monkeypatch):
    def always_fails(recipient, subject, body):
        raise smtplib.SMTPServerDisconnected("down")

    monkeypatch.setattr(emailer_mod, "SMTP_APP_PASSWORD", "fake-password-for-test")
    monkeypatch.setattr(emailer_mod, "_attempt_send", always_fails)
    emailer_mod._send("subject", "body")

    summary = emailer_mod.retry_failed_emails()
    assert summary == {"sent": 0, "still_failing": 1}
    assert len(emailer_mod.unresolved_failed_emails()) == 1


def test_retry_failed_emails_without_configured_password_reports_error(emailer_mod, db, monkeypatch):
    monkeypatch.setattr(emailer_mod, "SMTP_APP_PASSWORD", None)
    result = emailer_mod.retry_failed_emails()
    assert "error" in result
