"""Apply and verify the two-table exchange ACL in one PostgreSQL transaction."""
import os
import sys


TABLES = ("mall_point_exchanges", "mall_exchange_deliveries")
MUTABLE = ("create_started_at", "record_id", "status", "receipt", "credited_at", "next_attempt_at", "attempts")
ROLE = "journey_next_runtime"


def configure(connection, enabled, *, grant=True):
    from sqlalchemy import text

    for table in TABLES:
        name = "public." + table
        if enabled and grant:
            connection.execute(text(f"GRANT SELECT, INSERT ON TABLE {name} TO {ROLE}"))
        if enabled and grant and table == "mall_exchange_deliveries":
            connection.execute(text(f"GRANT UPDATE ({', '.join(MUTABLE)}) ON TABLE {name} TO {ROLE}"))
        for action in ("SELECT", "INSERT", "UPDATE", "DELETE", "TRUNCATE", "REFERENCES", "TRIGGER"):
            actual = connection.scalar(text("SELECT has_table_privilege(:role, :name, :action)"),
                                       {"role": ROLE, "name": name, "action": action})
            assert actual == (action == "SELECT" or (enabled and action == "INSERT")), "MALL_TABLE_ACL"
        columns = connection.scalars(text("SELECT attname FROM pg_attribute WHERE attrelid = to_regclass(:name) "
                                          "AND attnum > 0 AND NOT attisdropped"), {"name": name}).all()
        for column in columns:
            for action in ("INSERT", "UPDATE", "REFERENCES"):
                actual = connection.scalar(text("SELECT has_column_privilege(:role, :name, :column, :action)"),
                                           {"role": ROLE, "name": name, "column": column, "action": action})
                expected = enabled and (action == "INSERT" or action == "UPDATE" and
                                        table == "mall_exchange_deliveries" and column in MUTABLE)
                assert actual == expected, "MALL_COLUMN_ACL"


if __name__ == "__main__":
    from sqlalchemy import create_engine, text

    arguments = sys.argv[1:]
    assert arguments in (["enabled"], ["verify-enabled"], ["disabled"], ["rollback"], ["enabled", "restore"], ["disabled", "restore"])
    rehearsal = "restore" in arguments
    with create_engine(os.environ["DATABASE_URL"]).begin() as connection:
        if arguments == ["verify-enabled"]:
            connection.execute(text("SET TRANSACTION READ ONLY"))
        assert connection.scalar(text("SELECT current_database()")) == (
            "restore" if rehearsal else "journey_next_canary_20260901_c72fea5")
        assert connection.scalar(text("SELECT version_num FROM alembic_version")) == "0073_mall_exchange_delivery"
        if rehearsal:
            # pg_restore --no-owner --no-acl omits the cluster role and its 0072 SELECT grant.
            assert connection.scalar(text("SELECT current_user")) == "postgres"
            if not connection.scalar(text("SELECT EXISTS (SELECT FROM pg_roles WHERE rolname=:role)"), {"role": ROLE}):
                connection.execute(text(f"CREATE ROLE {ROLE}"))
            for table in TABLES:
                connection.execute(text(f"GRANT SELECT ON TABLE public.{table} TO {ROLE}"))
        if arguments == ["rollback"]:
            for table in TABLES:
                connection.execute(text(f"REVOKE INSERT ON TABLE public.{table} FROM {ROLE}"))
            connection.execute(text(f"REVOKE UPDATE ({', '.join(MUTABLE)}) ON TABLE public.mall_exchange_deliveries FROM {ROLE}"))
        configure(connection, enabled=arguments[0] in ("enabled", "verify-enabled"), grant=arguments[0] == "enabled")
