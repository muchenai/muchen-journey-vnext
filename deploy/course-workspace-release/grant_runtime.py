"""Grant only the table operations used by the course and account APIs."""
import os

# This script is shipped separately from the source tree in the offline package.
TABLE_ACCESS = {
    "account_learning_rounds": ("SELECT", "INSERT", "UPDATE"),
    "course_link_timers": ("SELECT", "INSERT", "UPDATE"),
    "course_answer_files": ("SELECT", "INSERT"),
    "academy_homeworks": ("SELECT", "INSERT", "UPDATE"),
    "academy_homework_recipients": ("SELECT", "INSERT"),
    "academy_homework_submissions": ("SELECT", "INSERT", "UPDATE"),
    "academy_homework_files": ("SELECT", "INSERT", "DELETE"),
    "academy_homework_notifications": ("SELECT", "INSERT", "UPDATE"),
}


def grant_read_access(connection):
    from sqlalchemy import text

    # Default privileges on new tables can include writes. Retain only wallet reads.
    connection.execute(text("REVOKE ALL PRIVILEGES ON TABLE public.mall_point_exchanges FROM journey_next_runtime"))
    connection.execute(text("GRANT SELECT ON TABLE public.mall_point_exchanges TO journey_next_runtime"))
    privilege = text("SELECT has_table_privilege('journey_next_runtime', 'public.mall_point_exchanges', :action)")
    assert connection.scalar(privilege, {"action": "SELECT"})
    assert not connection.scalar(privilege, {"action": "INSERT,UPDATE,DELETE,TRUNCATE"})


def grant_homework_access(connection):
    from sqlalchemy import text

    privilege = text("SELECT has_table_privilege('journey_next_runtime', :table, :action)")
    for table, actions in TABLE_ACCESS.items():
        name = "public." + table
        connection.execute(text(f"REVOKE ALL PRIVILEGES ON TABLE {name} FROM journey_next_runtime"))
        connection.execute(text(f"GRANT {', '.join(actions)} ON TABLE {name} TO journey_next_runtime"))
        for action in ("SELECT", "INSERT", "UPDATE", "DELETE", "TRUNCATE", "REFERENCES", "TRIGGER"):
            assert connection.scalar(privilege, {"table": name, "action": action}) == (action in actions)


if __name__ == "__main__":
    from sqlalchemy import create_engine, text

    with create_engine(os.environ["DATABASE_URL"]).begin() as connection:
        assert connection.scalar(text("SELECT current_database()")) == "journey_next_canary_20260901_c72fea5"
        assert connection.scalar(text("SELECT version_num FROM alembic_version")) == "0072_academy_homework_notices"
        grant_read_access(connection)
        grant_homework_access(connection)
