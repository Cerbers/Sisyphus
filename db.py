import sqlite3
from sqlite3.dbapi2 import Connection

SCHEMA = """
CREATE TABLE IF NOT EXISTS categories (
    id INTEGER PRIMARY KEY,
    name TEXT NOT NULL COLLATE NOCASE UNIQUE
);

CREATE TABLE IF NOT EXISTS entries (
    id INTEGER PRIMARY KEY,
    category_id INTEGER NOT NULL,
    name TEXT NOT NULL,
    due_at TEXT NOT NULL,
    repeat_seconds INTEGER,
    repeat_mode TEXT NOT NULL DEFAULT 'none',
    active INTEGER NOT NULL DEFAULT 1,

    CHECK (
        (repeat_mode = 'none' AND repeat_seconds IS NULL)
        OR (repeat_mode IN ('fixed', 'rolling') AND repeat_seconds > 0)
    ),
    CHECK (active IN (0, 1)),

    FOREIGN KEY (category_id) REFERENCES categories(id)
);

CREATE TABLE IF NOT EXISTS archive (
    id INTEGER PRIMARY KEY,
    category TEXT NOT NULL,
    name TEXT NOT NULL,
    status TEXT NOT NULL,
    stored_at TEXT NOT NULL,
    was_expiring_at TEXT,

    CHECK (status IN ('completed', 'expired'))
);

CREATE INDEX IF NOT EXISTS entries_category_id ON entries(category_id);
"""


def connect() -> Connection:
    connection = sqlite3.connect("timers.db")
    connection.row_factory = sqlite3.Row

    # Must be enabled separately for every connection.
    connection.execute("PRAGMA foreign_keys = ON")
    connection.executescript(SCHEMA)

    return connection


def create_category(connection: Connection, name: str) -> int:
    name = name.strip()

    if not name:
        raise ValueError("Category name cannot be empty")

    try:
        with connection:
            cursor = connection.execute(
                "INSERT INTO categories (name) VALUES (?)",
                (name,)
            )
        assert cursor.lastrowid is not None
        return cursor.lastrowid

    except sqlite3.IntegrityError:
        raise ValueError(f"Category already exists: {name}") from None


def get_categories(connection: Connection) -> list[sqlite3.Row]:
    return connection.execute(
        "SELECT id, name FROM categories ORDER BY name COLLATE NOCASE "
    ).fetchall()


def add_entry(
    connection: Connection,
    category_name: str,
    name: str,
    due_at: str,
    repeat_seconds: int | None = None,
    repeat_mode: str = "none",
) -> int:
    category_name = category_name.strip()
    name = name.strip()

    if not name:
        raise ValueError("Entry name cannot be empty")

    if repeat_mode not in ("none", "fixed", "rolling"):
        raise ValueError(f"Invalid repeat_mode: {repeat_mode}")

    category = connection.execute(
        "SELECT id FROM categories WHERE name = ? COLLATE NOCASE",
        (category_name,),
    ).fetchone()

    if category is None:
        raise ValueError(f"Unknown category: {category_name}")

    with connection:
        cursor = connection.execute(
            """
            INSERT INTO entries (
                category_id, name, due_at, repeat_seconds, repeat_mode
            )
            VALUES (?, ?, ?, ?, ?)
            """,
            (category["id"], name, due_at, repeat_seconds, repeat_mode),
        )
    assert cursor.lastrowid is not None
    return cursor.lastrowid

# TODO: Revise this function
def get_entries(connection, view="active"):
    # Only these hard-coded SQL fragments can enter the query.
    conditions = {
        "active": "",
        "daily": "AND e.repeat_seconds = 86400",
        "weekly": "AND e.repeat_seconds = 604800",
        "due_now": "AND e.due_at <= datetime('now')",
        "due_today": """
            AND date(e.due_at, 'localtime') <=
                date('now', 'localtime')
        """,
        "daily_or_due_today": """
            AND (
                e.repeat_seconds = 86400
                OR date(e.due_at, 'localtime') =
                   date('now', 'localtime')
            )
        """
    }

    if view not in conditions:
        raise ValueError(f"Unknown view: {view}")

    return connection.execute(
        f"""
        SELECT
            e.id,
            c.name AS category,
            e.name,
            e.due_at,
            e.repeat_seconds,
            e.repeat_mode
        FROM entries AS e
        JOIN categories AS c
            ON c.id = e.category_id
        WHERE e.active = 1
        {conditions[view]}
        ORDER BY c.name, e.due_at, e.name
        """
    ).fetchall()

def archive_entry(connection, category, name, status, was_expiring_at):
    """
    Insert a snapshot into archive.

    status must be 'completed' or 'expired'. Caller manages the transaction.
    """
    if status not in ("completed", "expired"):
        raise ValueError(f"Invalid archive status: {status}")

    category = category.strip()
    name = name.strip()

    if not category:
        raise ValueError("Archive category cannot be empty")
    if not name:
        raise ValueError("Archive name cannot be empty")

    cursor = connection.execute(
        """
        INSERT INTO archive (
            category, name, status, stored_at, was_expiring_at
        )
        VALUES (?, ?, ?, datetime('now'), ?)
        """,
        (category, name, status, was_expiring_at),
    )
    return cursor.lastrowid


def complete_entry(connection, entry_id):
    """
    Archive a completion snapshot, then:
    none: deactivate it.
    fixed: advance from previous due_at.
    rolling: reset to now + repeat_seconds.
    """
    entry = connection.execute(
        """
        SELECT
            e.name,
            e.due_at,
            e.repeat_seconds,
            e.repeat_mode,
            c.name AS category
        FROM entries AS e
        JOIN categories AS c
            ON c.id = e.category_id
        WHERE e.id = ? AND e.active = 1
        """,
        (entry_id,),
    ).fetchone()

    if entry is None:
        raise ValueError(f"No active entry with id {entry_id}")

    mode = entry["repeat_mode"]

    with connection:
        archive_entry(
            connection,
            category=entry["category"],
            name=entry["name"],
            status="completed",
            was_expiring_at=entry["due_at"],
        )

        if mode == "none":
            connection.execute(
                "UPDATE entries SET active = 0 WHERE id = ?",
                (entry_id,),
            )
            return None

        anchor = "due_at" if mode == "fixed" else "'now'"
        connection.execute(
            f"""
            UPDATE entries
            SET due_at = datetime({anchor}, '+' || repeat_seconds || ' seconds')
            WHERE id = ?
            """,
            (entry_id,),
        )

    updated = connection.execute(
        "SELECT due_at FROM entries WHERE id = ?",
        (entry_id,),
    ).fetchone()
    return updated["due_at"]


def delete_entry(connection: Connection, entry_id: int) -> None:
    """Permanently remove an active entry. Does not write an archive row."""
    with connection:
        cursor = connection.execute(
            "DELETE FROM entries WHERE id = ? AND active = 1",
            (entry_id,),
        )
        if cursor.rowcount != 1:
            raise ValueError(f"No active entry with id {entry_id}")


def process_expired_entries(connection):
    expired = connection.execute(
        """
        SELECT
            e.id,
            e.name,
            e.due_at,
            e.repeat_seconds,
            e.repeat_mode,
            c.name AS category
        FROM entries AS e
        JOIN categories AS c
            ON c.id = e.category_id
        WHERE e.active = 1
          AND e.due_at <= datetime('now')
        """
    ).fetchall()

    if not expired:
        return 0

    archived_count = 0

    with connection:
        for entry in expired:
            if entry["repeat_mode"] == "fixed":
                due_at = entry["due_at"]

                while connection.execute(
                    "SELECT ? <= datetime('now')",
                    (due_at,),
                ).fetchone()[0]:
                    archive_entry(
                        connection,
                        category=entry["category"],
                        name=entry["name"],
                        status="expired",
                        was_expiring_at=due_at,
                    )
                    archived_count += 1
                    due_at = connection.execute(
                        "SELECT datetime(?, '+' || ? || ' seconds')",
                        (due_at, entry["repeat_seconds"]),
                    ).fetchone()[0]

                connection.execute(
                    "UPDATE entries SET due_at = ? WHERE id = ?",
                    (due_at, entry["id"]),
                )
            else:
                archive_entry(
                    connection,
                    category=entry["category"],
                    name=entry["name"],
                    status="expired",
                    was_expiring_at=entry["due_at"],
                )
                archived_count += 1
                connection.execute(
                    "UPDATE entries SET active = 0 WHERE id = ?",
                    (entry["id"],),
                )

    return archived_count