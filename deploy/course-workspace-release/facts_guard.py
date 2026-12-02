"""Read-only fingerprints of every existing business table, including AI history."""
import hashlib
import json
import re
from sqlalchemy import create_engine, text
from journey_api.config import get_settings

def fingerprint_query(table):
    assert re.fullmatch(r"[a-z][a-z0-9_]*", table)
    value = "to_jsonb(t)"
    if table == "exploration_materials":
        # A legacy row and its additive defaults must fingerprint identically.
        # A changed purpose, completion flag or storage format remains visible.
        defaults = "jsonb_build_object('purpose', 'exploration', 'complete', true, 'chunked', false)"
        value = f"CASE WHEN to_jsonb(t) @> {defaults} THEN to_jsonb(t) - 'purpose' - 'complete' - 'chunked' ELSE to_jsonb(t) END"
    elif table == "submission_versions":
        # The nullable provenance field is absent at 0064. Preserve every non-null value in the comparison.
        value = "CASE WHEN to_jsonb(t)->>'completion_source' IS NULL THEN to_jsonb(t) - 'completion_source' ELSE to_jsonb(t) END"
    return text(f'SELECT count(*), md5(COALESCE(string_agg(md5(({value})::text), \'\' ORDER BY md5(({value})::text)), \'\')) FROM "{table}" t')


def finished_edition(edition, state):
    for material in edition.get("materials", []):
        key = material["id"]
        if material["kind"] == "video":
            if not state.get("watches", {}).get(key, {}).get("completed"):
                return False
        elif key not in state.get("opened", []):
            return False
    for chapter in edition.get("chapters", []):
        progress = state.get("chapters", {}).get(chapter["id"], {})
        keys = ([task["id"] for task in chapter["assessments"]] if "assessments" in chapter
                else [name for name in ("exam", "homework") if chapter.get(name)])
        for key in keys:
            answer = progress.get("assessments", {}).get(key)
            if not answer and key in ("exam", "homework"):
                answer = progress.get(key)
            if not answer or answer.get("status", "passed") != "passed":
                return False
    return True


def study_record_fingerprint(connection, project_legacy_receipts):
    # At 0065 compute the exact expected post-migration row. At 0072 hash the
    # stored row verbatim, so a missing, extraneous or incorrect receipt fails.
    # Hash the PostgreSQL JSONB representation to preserve numeric precision.
    if project_legacy_receipts:
        query = """
            SELECT to_jsonb(r)::text AS original, r.state, r.revision,
                   coalesce(c.live, c.draft) AS edition, a.id AS award,
                   jsonb_set(to_jsonb(r), '{state,completionReview}', jsonb_build_object(
                       'legacy', true, 'rewardXp', a.xp, 'awardedXp', a.xp,
                       'reviewedAt', to_char(a.created_at, 'YYYY-MM-DD"T"HH24:MI:SS') ||
                           CASE WHEN a.created_at = date_trunc('second', a.created_at) THEN ''
                                ELSE to_char(a.created_at, '.US') END || '+00:00'
                   ))::text AS expected
            FROM course_study_records r
            LEFT JOIN workspace_courses c ON c.id = r.course_id AND c.scope = 'academy'
            LEFT JOIN course_study_awards a ON a.course_id = c.id AND a.user_id = r.user_id
                 AND a.organization_id = c.organization_id AND a.award_key = 'series-completion'
        """
    else:
        query = "SELECT to_jsonb(r)::text AS original FROM course_study_records r"
    ordered = text(query + " ORDER BY r.course_id, r.user_id, r.revision").execution_options(yield_per=256)
    digest = hashlib.sha256()
    count = 0
    for row in connection.execute(ordered).mappings():
        value = row["original"]
        if (project_legacy_receipts and row["award"] and row["edition"] and not row["state"].get("completionReview")
                and row["revision"] == row["edition"].get("learningRevision")
                and finished_edition(row["edition"], row["state"])):
            value = row["expected"]
        digest.update(value.encode("utf-8") + b"\n")
        count += 1
    return [count, digest.hexdigest()]


def snapshot(connection):
    connection.execute(text("SET TRANSACTION ISOLATION LEVEL REPEATABLE READ, READ ONLY"))
    connection.execute(text("SET LOCAL TIME ZONE 'UTC'"))
    tables = connection.execute(text("SELECT table_name FROM information_schema.tables WHERE table_schema='public' AND table_type='BASE TABLE' ORDER BY table_name")).scalars().all()
    source = connection.scalar(text("SELECT version_num FROM alembic_version"))
    result = {}
    for table in tables:
        assert re.fullmatch(r"[a-z][a-z0-9_]*", table)
        if table in {"alembic_version", "worker_heartbeats", "directory_sync", "directory_members"}:
            continue
        if table == "course_study_records":
            result[table] = study_record_fingerprint(connection, source == "0065_submit_completion_source")
            continue
        row = connection.execute(fingerprint_query(table)).one()
        result[table] = list(row)
    return result


if __name__ == "__main__":
    with create_engine(get_settings().database_url).connect() as connection:
        print(json.dumps(snapshot(connection), sort_keys=True))
