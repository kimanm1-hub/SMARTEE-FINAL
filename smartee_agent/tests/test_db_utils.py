"""
Tests for db_utils.connect -- confirms WAL mode and the busy_timeout
pragma actually take effect, and that it doesn't change ordinary query
behavior for callers.
"""

import sqlite3

import db_utils


def test_connect_enables_wal_mode(tmp_path):
    db_path = tmp_path / "wal_test.db"
    conn = db_utils.connect(db_path)
    mode = conn.execute("PRAGMA journal_mode").fetchone()[0]
    conn.close()
    assert mode.lower() == "wal"


def test_connect_sets_busy_timeout(tmp_path):
    db_path = tmp_path / "wal_test2.db"
    conn = db_utils.connect(db_path)
    timeout_ms = conn.execute("PRAGMA busy_timeout").fetchone()[0]
    conn.close()
    assert timeout_ms == db_utils.BUSY_TIMEOUT_MS


def test_connect_defaults_to_row_factory(tmp_path):
    db_path = tmp_path / "wal_test3.db"
    conn = db_utils.connect(db_path)
    conn.execute("CREATE TABLE t (a TEXT)")
    conn.execute("INSERT INTO t VALUES ('hello')")
    row = conn.execute("SELECT a FROM t").fetchone()
    conn.close()
    assert row["a"] == "hello"  # dict-style access only works with Row factory


def test_connect_row_factory_false_gives_plain_tuples(tmp_path):
    db_path = tmp_path / "wal_test4.db"
    conn = db_utils.connect(db_path, row_factory=False)
    conn.execute("CREATE TABLE t (a TEXT)")
    conn.execute("INSERT INTO t VALUES ('hello')")
    row = conn.execute("SELECT a FROM t").fetchone()
    conn.close()
    assert row == ("hello",)


def test_wal_mode_persists_across_a_second_plain_connection(tmp_path):
    """journal_mode is a property of the database FILE, not the
    connection -- once set, even a connection that doesn't ask for WAL
    again should still see it."""
    db_path = tmp_path / "wal_test5.db"
    conn1 = db_utils.connect(db_path)
    conn1.execute("CREATE TABLE t (a TEXT)")
    conn1.commit()
    conn1.close()

    conn2 = sqlite3.connect(db_path)  # plain connect, no WAL pragma requested
    mode = conn2.execute("PRAGMA journal_mode").fetchone()[0]
    conn2.close()
    assert mode.lower() == "wal"


def test_two_connections_can_read_while_one_holds_a_write_transaction(tmp_path):
    """The actual point of WAL: a reader is never blocked by an
    in-progress writer. Under the old default journal mode this read
    would block until the writer committed; under WAL it succeeds
    immediately."""
    db_path = tmp_path / "wal_test6.db"
    setup = db_utils.connect(db_path)
    setup.execute("CREATE TABLE t (a TEXT)")
    setup.execute("INSERT INTO t VALUES ('existing')")
    setup.commit()
    setup.close()

    writer = db_utils.connect(db_path)
    writer.execute("BEGIN")
    writer.execute("INSERT INTO t VALUES ('mid-write')")  # not committed yet

    reader = db_utils.connect(db_path)
    row = reader.execute("SELECT COUNT(*) AS n FROM t").fetchone()
    reader.close()

    writer.commit()
    writer.close()

    assert row["n"] == 1  # read succeeded without waiting for the writer's commit
