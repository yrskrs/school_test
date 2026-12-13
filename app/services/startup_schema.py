"""Idempotent additive upgrades for the existing SQLite/PostgreSQL schema."""
from sqlalchemy import inspect, text


def ensure_legacy_columns(engine):
    upgrades = {
        "teachers": {"subject": "VARCHAR(100)", "classes": "VARCHAR(255)", "auth_nonce": "VARCHAR(64)"},
        "tests": {"use_fuzzy_matching": "BOOLEAN DEFAULT FALSE",
            "max_attempts": "INTEGER", "allow_outside_class": "BOOLEAN NOT NULL DEFAULT FALSE",
            "class_names": "JSON"},
        "test_sessions": {"roster_class_id": "INTEGER REFERENCES roster_classes(id)",
            "roster_subject_id": "INTEGER REFERENCES roster_subjects(id)",
            "class_name": "VARCHAR(50)",
            "lesson_date": "VARCHAR(10)", "lesson_number": "INTEGER",
            "shared_code": "VARCHAR(20)",
            "scheduled_start_at": "TIMESTAMP"},
        "student_attempts": {"outside_student_id": "VARCHAR(36)", "roster_student_id": "INTEGER REFERENCES roster_students(id)", "auth_nonce": "VARCHAR(64)", "progress_state": "JSON", "updated_at": "TIMESTAMP WITH TIME ZONE" if engine.dialect.name == "postgresql" else "TIMESTAMP"},
    }
    for table, definitions in upgrades.items():
        if table in ('test_sessions', 'student_attempts') and not inspect(engine).has_table(table):
            continue
        present = {column["name"] for column in inspect(engine).get_columns(table)}
        for column, declaration in definitions.items():
            if column not in present:
                # Each change has its own transaction; errors roll back and
                # surface instead of leaving PostgreSQL in an aborted transaction.
                with engine.begin() as connection:
                    connection.execute(text(f"ALTER TABLE {table} ADD COLUMN {column} {declaration}"))

    # Model-declared indexes are created by create_all only on fresh databases;
    # add the ones introduced after the table already existed.
    legacy_indexes = {
        "test_sessions": {
            "ix_test_sessions_shared_code": "CREATE INDEX IF NOT EXISTS ix_test_sessions_shared_code ON test_sessions (shared_code)",
        },
    }
    inspector = inspect(engine)
    for table, definitions in legacy_indexes.items():
        if not inspector.has_table(table):
            continue
        present_indexes = {index["name"] for index in inspector.get_indexes(table)}
        for name, statement in definitions.items():
            if name not in present_indexes:
                with engine.begin() as connection:
                    connection.execute(text(statement))
