"""Rehearse course workspace and profile upgrades in an isolated populated database."""
import hashlib
import json
import os
import subprocess
import sys
import uuid
from pathlib import Path

from sqlalchemy import create_engine, text
from sqlalchemy.engine import make_url

sys.path.insert(0, str(Path(__file__).resolve().parent))
sys.path.insert(0, str(Path(__file__).resolve().parents[2]))
from facts_guard import snapshot
from grant_runtime import TABLE_ACCESS, grant_homework_access, grant_read_access
from journey_api.fixtures import ASSIGNMENT_ID, LEARNER_ID, OPERATOR_ID, ORGANIZATION_ID
from scripts.wp06_ops import COURSE_WORKSPACE_TABLES as TABLES
from scripts.wp06_ops import ACADEMY_HOMEWORK_TABLES

SOURCE = "0060_migrated_ai_ownership"
TARGET = "0063_admin_video_storage"
url = make_url(os.environ["DATABASE_URL"])
if os.environ.get("APP_ENV") != "test" or url.database != "journey_course_workspace_drill_test":
    raise RuntimeError("DISPOSABLE_DATABASE_REQUIRED")
engine = create_engine(url)


def alembic(command, revision):
    subprocess.run(["alembic", command, revision], check=True)


def facts():
    with engine.connect() as conn:
        return snapshot(conn)


alembic("upgrade", SOURCE)
subprocess.run([sys.executable, "-m", "journey_api.seed", "--with-formal-journey"], check=True)
media = b"pre-upgrade media"
params = {
    "org": ORGANIZATION_ID, "issuer": OPERATOR_ID, "learner": LEARNER_ID,
    "material": uuid.uuid4(), "file": uuid.uuid4(), "video": uuid.uuid4(),
    "course": uuid.uuid4(), "size": len(media), "data": media,
    "digest": hashlib.sha256(media).hexdigest(),
}
with engine.begin() as conn:
    conn.execute(text("""
        INSERT INTO exploration_materials
            (id, organization_id, uploaded_by, name, kind, mime, size, sha256, content)
        VALUES (:material, :org, :issuer, 'original.pdf', 'file', 'application/pdf', :size, :digest, :data)
    """), params)
    conn.execute(text("""
        INSERT INTO knowledge_files (id, organization_id, created_by, size, complete, metadata_json)
        VALUES (:file, :org, :issuer, :size, true, '{}')
    """), params)
    conn.execute(text("INSERT INTO knowledge_chunks (file_id, position, data) VALUES (:file, 0, :data)"), params)
    conn.execute(text("""
        INSERT INTO academy_videos (id, organization_id, created_by, file_name, mime_type, size, complete, sha256)
        VALUES (:video, :org, :issuer, 'original.mp4', 'video/mp4', :size, true, :digest)
    """), params)
    conn.execute(text("INSERT INTO academy_video_chunks (video_id, position, data) VALUES (:video, 0, :data)"), params)
    conn.execute(text("""
        INSERT INTO academy_courses (id, organization_id, author_id, kind, visibility, review_reason, video_id, revision, content)
        VALUES (:course, :org, :issuer, 'internal', 'published', '', :video, 3, '{"title":"Original course"}')
    """), params)
    conn.execute(text("""
        INSERT INTO academy_learning_records
            (organization_id, user_id, course_id, favorite, seconds, duration, progress, completed)
        VALUES (:org, :learner, :course, true, 72, 120, 60, false)
    """), params)

before = facts()
alembic("upgrade", TARGET)
for attempt in range(2):
    after = facts()
    assert set(after) - set(before) == set(TABLES), "UNEXPECTED_TABLE_DELTA"
    assert {table: after[table] for table in before} == before, "EXISTING_RECORD_CHANGED"
    assert all(after[table][0] == 0 for table in TABLES), "UNEXPECTED_NEW_RECORDS"
    with engine.connect() as conn:
        assert conn.scalar(text("SELECT version_num FROM alembic_version")) == TARGET
        assert conn.execute(text("""
            SELECT purpose, complete, chunked, content
            FROM exploration_materials WHERE id = :material
        """), params).one() == ("exploration", True, False, media)
        # Check the exact 2 GiB boundary on all widened columns without a 2 GiB fixture.
        for table, key in (("academy_videos", "video"), ("knowledge_files", "file"), ("exploration_materials", "material")):
            assert conn.scalar(text(f'UPDATE {table} SET size = 2147483648 WHERE id=:{key} RETURNING size'), params) == 2147483648
        conn.rollback()
    if attempt == 0:
        alembic("downgrade", SOURCE)
        assert facts() == before, "DOWNGRADE_CHANGED_EXISTING_RECORD"
        alembic("upgrade", TARGET)

with engine.connect() as conn:
    if not conn.scalar(text("SELECT EXISTS (SELECT FROM pg_roles WHERE rolname='journey_next_runtime')")):
        conn.execute(text("CREATE ROLE journey_next_runtime NOLOGIN"))
    table_names = ", ".join("public." + name for name in TABLES)
    conn.execute(text(f"GRANT SELECT, INSERT, UPDATE, DELETE ON TABLE {table_names} TO journey_next_runtime"))
    for table in TABLES:
        for privilege in ("SELECT", "INSERT", "UPDATE", "DELETE"):
            assert conn.scalar(text("SELECT has_table_privilege('journey_next_runtime', :table, :privilege)"),
                               {"table": "public." + table, "privilege": privilege})
    conn.rollback()

with engine.begin() as conn:
    conn.execute(text("""
        INSERT INTO workspace_courses (id, organization_id, author_id, scope, draft)
        VALUES (:course, :org, :issuer, 'village', '{}')
    """), params)
    conn.execute(text("""
        INSERT INTO course_study_records (course_id, user_id, revision, state)
        VALUES (:course, :learner, 1, '{"reflection":"Original chapter reflection"}')
    """), params)
guard = subprocess.run(["alembic", "downgrade", SOURCE], capture_output=True, text=True)
assert guard.returncode != 0 and "Preserve course learning records" in guard.stderr
with engine.connect() as conn:
    assert conn.scalar(text("SELECT version_num FROM alembic_version")) == TARGET
    assert conn.scalar(text("SELECT state->>'reflection' FROM course_study_records WHERE course_id=:course"), params) == "Original chapter reflection"
print("0060 -> 0063: original media and learner records preserved, 2 GiB metadata accepted, nine table grants verified; replay and populated downgrade protection passed.", flush=True)

# Exercise the exact live baseline with a completed grant and a saved chapter reflection.
profile_head = "0064_profile_mall_points"
with engine.begin() as conn:
    conn.execute(text("""
        INSERT INTO offline_experience_grants (id, organization_id, user_id, issuer_id, batch, reason, points, xp, content)
        VALUES (:grant_id, :org, :learner, :issuer, 'pre-upgrade training', 'Training completed', 3, 30, '{}')
    """), {**params, "grant_id": uuid.uuid4()})
before_profile = facts()
for attempt in range(2):
    alembic("upgrade", profile_head)
    with engine.connect() as conn:
        assert conn.scalar(text("SELECT version_num FROM alembic_version")) == profile_head
    after = facts()
    assert after.pop("mall_point_exchanges")[0] == 0
    assert after == before_profile, "PROFILE_UPGRADE_CHANGED_EXISTING_RECORD"
    if attempt == 0:
        alembic("downgrade", TARGET)
        assert facts() == before_profile, "PROFILE_DOWNGRADE_CHANGED_EXISTING_RECORD"

with engine.begin() as conn:
    if not conn.scalar(text("SELECT EXISTS (SELECT FROM pg_roles WHERE rolname='journey_next_runtime')")):
        conn.execute(text("CREATE ROLE journey_next_runtime NOLOGIN"))
    conn.execute(text("GRANT SELECT, INSERT, UPDATE, DELETE ON mall_point_exchanges TO journey_next_runtime"))
    grant_read_access(conn)
    conn.execute(text("""
        INSERT INTO mall_point_exchanges (id, organization_id, user_id, request_key, points, spent_xp)
        VALUES (:exchange_id, :org, :learner, 'isolated-rehearsal', 2, 20)
    """), {**params, "exchange_id": uuid.uuid4()})
populated = facts()
guard = subprocess.run(["alembic", "downgrade", TARGET], capture_output=True, text=True)
assert guard.returncode != 0 and "Cannot downgrade while recorded mall point exchanges exist." in guard.stderr
with engine.connect() as conn:
    assert conn.scalar(text("SELECT version_num FROM alembic_version")) == profile_head
assert facts() == populated, "REFUSED_DOWNGRADE_CHANGED_EXISTING_RECORD"
print("0063 -> 0064: all existing business fingerprints preserved, empty ledger replay passed, "
      "runtime ledger access is read-only, populated ledger downgrade refused.", flush=True)

# Use the historical insertion shape so this answer exists before the new column.
params.update(submission=uuid.uuid4(), version=uuid.uuid4(), assignment=ASSIGNMENT_ID,
              ai_use=json.dumps(dict(used=False, purpose=None, model_version=None, prompt_version=None,
                                     output_is_advisory_only=True)))
with engine.begin() as conn:
    conn.execute(text("""
        INSERT INTO submissions (id, organization_id, assignment_id, current_version_no)
        VALUES (:submission, :org, :assignment, 1)
    """), params)
    conn.execute(text("""
        INSERT INTO submission_versions (id, submission_id, version_no, body, ai_use, created_by)
        VALUES (:version, :submission, 1, 'An answer submitted before the update', CAST(:ai_use AS jsonb), :learner)
    """), params)
old_facts = facts()
completion_head = "0065_submit_completion_source"
alembic("upgrade", completion_head)
with engine.connect() as conn:
    assert conn.scalar(text("SELECT version_num FROM alembic_version")) == completion_head
    assert conn.execute(text("SELECT completion_source FROM submission_versions WHERE id=:version"), params).one() == (None,)
assert facts() == old_facts, "EXPLORATION_UPGRADE_CHANGED_EXISTING_RECORD"
alembic("downgrade", profile_head)
assert facts() == old_facts
alembic("upgrade", completion_head)
with engine.begin() as conn:
    conn.execute(text("""
        INSERT INTO submission_versions (id, submission_id, version_no, body, ai_use, created_by, completion_source)
        VALUES (:marked, :submission, 2, 'A submitted revision', CAST(:ai_use AS jsonb), :learner, 'SUBMISSION')
    """), {**params, "marked": uuid.uuid4()})
populated = facts()
guard = subprocess.run(["alembic", "downgrade", profile_head], capture_output=True, text=True)
assert guard.returncode != 0 and "Cannot remove recorded submission completion sources." in guard.stderr
assert facts() == populated
print("0064 -> 0065: old answers and wallet ledger retained, nullable column replay passed, "
      "recorded completion provenance prevents a destructive downgrade.", flush=True)

# Model records already present on the exact 0065 baseline. Only a completed
# current edition with a matching series award should acquire a legacy receipt.
edition = {"learningRevision": 2, "materials": [{"kind": "video", "id": "v"}, {"kind": "link", "id": "link"}],
           "chapters": [{"id": "old", "exam": True}, {"id": "new", "assessments": [{"id": "assignment"}]}]}
finished = {"opened": ["link"], "watches": {"v": {"completed": True}}, "chapters": {
    "old": {"exam": {"answer": "saved"}}, "new": {"assessments": {"assignment": {"status": "passed"}}}}}
manual = {"status": "approved", "reviewedBy": "prior-staff"}
cases = [
    ("academy", 2, finished, True),
    ("academy", 1, finished, True),
    ("academy", 2, finished, False),
    ("academy", 2, {**finished, "opened": []}, True),
    ("academy", 2, {**finished, "chapters": {}}, True),
    ("academy", 2, {**finished, "completionReview": manual}, True),
    ("village", 2, finished, True),
]
study_ids = []
with engine.begin() as conn:
    for scope, revision, state, credited in cases:
        course_id = uuid.uuid4()
        study_ids.append(course_id)
        values = {**params, "course": course_id, "edition": json.dumps(edition), "state": json.dumps(state),
                  "rev": revision, "scope": scope, "award": uuid.uuid4()}
        conn.execute(text("""INSERT INTO workspace_courses (id, organization_id, author_id, scope, draft, live)
            VALUES (:course, :org, :issuer, :scope, '{}', CAST(:edition AS json))"""), values)
        conn.execute(text("""INSERT INTO course_study_records (course_id, user_id, revision, state)
            VALUES (:course, :learner, :rev, CAST(:state AS json))"""), values)
        if credited:
            conn.execute(text("""INSERT INTO course_study_awards
                (id, organization_id, user_id, course_id, scope, title, award_key, xp, created_at)
                VALUES (:award, :org, :learner, :course, :scope, 'Series', 'series-completion',
                        31, '2026-01-01T12:00:00.123400+00:00')"""), values)

before_homework = facts()
homework_head = "0072_academy_homework_notices"
assert set(TABLE_ACCESS) == set(ACADEMY_HOMEWORK_TABLES)
# Exercise receipt timestamps with a non-UTC PostgreSQL session, including
# fractional seconds, while preserving the caller's connection settings.
os.environ["PGOPTIONS"] = os.environ.get("PGOPTIONS", "") + " -c timezone=Asia/Shanghai"
for attempt in range(2):
    alembic("upgrade", homework_head)
    after = facts()
    assert set(after) - set(before_homework) == set(ACADEMY_HOMEWORK_TABLES)
    assert all(after[name][0] == 0 for name in ACADEMY_HOMEWORK_TABLES)
    assert {name: after[name] for name in before_homework} == before_homework, "UNEXPECTED_HOMEWORK_MIGRATION_CHANGE"
    with engine.begin() as conn:
        assert conn.scalar(text("SELECT version_num FROM alembic_version")) == homework_head
        for i, course_id in enumerate(study_ids):
            expected = dict(cases[i][2])
            if i == 0:
                expected["completionReview"] = {"legacy": True, "rewardXp": 31, "awardedXp": 31,
                                                "reviewedAt": "2026-01-01T12:00:00.123400+00:00"}
            assert conn.scalar(text("SELECT state FROM course_study_records WHERE course_id=:id"),
                               {"id": course_id}) == expected
        grant_homework_access(conn)
        grant_read_access(conn)
    if attempt == 0:
        alembic("downgrade", completion_head)
        assert facts() == before_homework
        with engine.connect() as conn:
            for i, course_id in enumerate(study_ids):
                assert conn.scalar(text("SELECT state FROM course_study_records WHERE course_id=:id"),
                                   {"id": course_id}) == cases[i][2]

with engine.begin() as conn:
    conn.execute(text("""INSERT INTO academy_homework_notifications
        (id, organization_id, learner_id, title, event_type, details)
        VALUES (:id, :org, :learner, 'Preserve this notice', 'review', '{}')"""), {**params, "id": uuid.uuid4()})
protected = facts()
refused = subprocess.run(["alembic", "downgrade", completion_head], capture_output=True, text=True)
assert refused.returncode != 0 and "已有学员作业通知" in refused.stderr
assert facts() == protected, "REFUSED_HOMEWORK_DOWNGRADE_CHANGED_RECORDS"
# Verify the timer's own downgrade guard independently of later tables.
with engine.begin() as conn:
    conn.execute(text("DELETE FROM academy_homework_notifications"))
alembic("downgrade", "0067_course_link_timers")
with engine.begin() as conn:
    conn.execute(text("""INSERT INTO course_link_timers
        (id, organization_id, user_id, scope, course_id, revision, material_id, started_at,
         last_seen_at, elapsed_ms, active)
        VALUES (:id, :org, :learner, 'academy', :course, 2, 'link', now(), now(), 1500, false)"""),
        {**params, "id": uuid.uuid4(), "course": study_ids[0]})
timer_facts = facts()
refused = subprocess.run(["alembic", "downgrade", completion_head], capture_output=True, text=True)
assert refused.returncode != 0 and "Preserve existing external course study time" in refused.stderr
assert facts() == timer_facts, "REFUSED_TIMER_DOWNGRADE_CHANGED_RECORDS"
alembic("upgrade", homework_head)
with engine.connect() as conn:
    assert conn.scalar(text("SELECT sum(elapsed_ms) FROM course_link_timers")) == 1500
print("0065 -> 0072: verified all eight tables, exact legacy completion receipts, original course data, "
      "runtime grants, clean downgrade/replay and populated downgrade refusal.", flush=True)

delivery_head = "0073_mall_exchange_delivery"
before_deliveries = facts()
assert before_deliveries["mall_point_exchanges"][0] > 0
with engine.begin() as conn:
    # Simulate an installation whose default grants give the runtime role writes.
    conn.execute(text("ALTER DEFAULT PRIVILEGES IN SCHEMA public GRANT ALL ON TABLES TO journey_next_runtime"))
for attempt in range(2):
    alembic("upgrade", delivery_head)
    after = facts()
    assert after.pop("mall_exchange_deliveries")[0] == 0, "HISTORICAL_EXCHANGE_QUEUED"
    assert after == before_deliveries, "DELIVERY_UPGRADE_CHANGED_EXISTING_RECORD"
    with engine.connect() as conn:
        assert conn.scalar(text("SELECT version_num FROM alembic_version")) == delivery_head
        for table in ("public.mall_point_exchanges", "public.mall_exchange_deliveries"):
            privileges = {"table": table}
            assert conn.scalar(text("SELECT has_table_privilege('journey_next_runtime', :table, 'SELECT')"), privileges)
            assert not conn.scalar(text("SELECT has_table_privilege('journey_next_runtime', :table, "
                                        "'INSERT, UPDATE, DELETE, TRUNCATE, REFERENCES, TRIGGER')"), privileges)
            assert not conn.scalar(text("SELECT has_any_column_privilege('journey_next_runtime', :table, "
                                        "'INSERT, UPDATE, REFERENCES')"), privileges)
    if attempt == 0:
        alembic("downgrade", homework_head)
        assert facts() == before_deliveries, "EMPTY_DELIVERY_DOWNGRADE_CHANGED_EXISTING_RECORD"

with engine.begin() as conn:
    exchange = {**params, "id": uuid.uuid4(), "target_hash": "a" * 64}
    conn.execute(text("""INSERT INTO mall_point_exchanges (id, organization_id, user_id, request_key, points, spent_xp)
        VALUES (:id, :org, :learner, 'delivery-rehearsal', 1, 10)"""), exchange)
    conn.execute(text("""INSERT INTO mall_exchange_deliveries (exchange_id, target_hash, open_id, status, attempts)
        VALUES (:id, :target_hash, 'test-employee', 'pending', 0)"""), exchange)
protected = facts()
refused = subprocess.run(["alembic", "downgrade", homework_head], capture_output=True, text=True)
assert refused.returncode != 0 and "已有公司积分兑换单" in refused.stderr
assert facts() == protected, "REFUSED_DELIVERY_DOWNGRADE_CHANGED_RECORDS"
with engine.connect() as conn:
    assert conn.scalar(text("SELECT version_num FROM alembic_version")) == delivery_head
print("0072 -> 0073: preserved prior business records, created an empty delivery queue with read-only runtime access, "
      "verified replay and refused downgrade of a pending delivery.", flush=True)
