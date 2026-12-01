"""Render the single-purpose protected SSH operation. Never store the rendered stdin."""
import argparse
import base64
from contextlib import redirect_stdout
import hashlib
import json
import os
from pathlib import Path
import re
import socket
import stat
import subprocess
import sys
from urllib.parse import urlsplit


RELEASE = "49eaf7eb4ee93b11b99aff519a2f59e283f3c636"
SCHEMA = "0065_submit_completion_source"
ORG = "10000000-0000-4000-8000-000000000001"
DB = "journey_next_canary_20260901_c72fea5"
IMAGES = {
    "api": "sha256:bc317858530683d569205e314de9fbb8c8424cfcc0a6528c3c391f507c9a8273",
    "web": "sha256:e7b072b9a800623b1496d561619c90b1c8bea35e4a89ed9173207cead8787f28",
    "dbrestore": "ghcr.io/muchenai/muchen-journey-vnext-dbrestore@sha256:1517ffbd8fdf7c4946535604bfa8df5299456b7749e5396c0edcbb345fe76d6a",
}
ROOT = Path("/srv/journey-next-production/canary")
PROJECT = "journey-next-greenfield-canary"
SOURCES = {
    "host.py": "deploy/tester_exploration_reset/host.py",
    "deploy/tester_exploration_reset/scope.py": "deploy/tester_exploration_reset/scope.py",
    "deploy/tester_exploration_reset/apply.py": "deploy/tester_exploration_reset/apply.py",
    "canary_schema_upgrade.py": "scripts/canary_schema_upgrade.py",
    "wp31_database_snapshot.py": "scripts/wp31_database_snapshot.py",
    "db_facts_control.py": "deploy/production/db_facts.py",
    "restore_backup.py": "deploy/academy-release/restore_backup.py",
    "diagnose_backup.py": "deploy/admin-reviewed/diagnose_backup.py",
    "disk_space.py": "deploy/academy-release/disk_space.py",
}


def require(condition, reason):
    if not condition:
        raise RuntimeError(reason)


def check_parameters(mode, fingerprint, backup_key, run_id, attempt):
    require(mode in {"plan", "apply"}, "MODE")
    require(re.fullmatch(r"[1-9][0-9]{5,19}", run_id) and re.fullmatch(r"[1-9][0-9]{0,3}", attempt), "RUN_ID")
    if mode == "plan":
        require(fingerprint == "" and backup_key == "", "PLAN_INPUTS")
    else:
        require(re.fullmatch(r"[0-9a-f]{64}", fingerprint), "PLAN_FINGERPRINT")
        require(32 <= len(backup_key) <= 4096 and not any(c in backup_key for c in "\r\n\0"), "BACKUP_KEY_INVALID")


# Each invocation independently guards the connection actually used by the ORM.
# The live migrator connects only through the verified, existing release environment.
DB_ENTRY = """
import json, os, sys
from sqlalchemy import text
from sqlalchemy.orm import Session
from journey_api.db import engine
from journey_api.config import get_settings
from deploy.tester_exploration_reset.scope import build_plan, public_summary
from deploy.tester_exploration_reset.apply import apply_reset, MARKER_ID, AUDIT_ACTION, OPERATION
from journey_api.models import AuditEntry

mode, location, fingerprint, backup_digest = sys.argv[1:]
try:
    expected = ('restore','postgres') if location == 'restore' else (DB,'journey_next_migrator')
    with Session(engine, autoflush=False) as session, session.begin():
        if mode in ('plan', 'receipt'):
            session.execute(text('SET TRANSACTION ISOLATION LEVEL REPEATABLE READ, READ ONLY'))
        actual = session.execute(text("SELECT current_database(), current_user")).one()
        if tuple(actual) != expected or session.execute(text('SELECT version_num FROM alembic_version')).scalars().all() != [SCHEMA]:
            raise RuntimeError('DATABASE_IDENTITY_OR_SCHEMA')
        settings = get_settings()
        if (os.environ.get('APP_RELEASE') != RELEASE or str(settings.feishu_learner_organization_id) != ORG
                or not settings.feishu_app_id or settings.app_env != 'production'):
            raise RuntimeError('APPLICATION_SCOPE')
        if mode in ('plan', 'receipt'):
            if session.scalar(text('SHOW transaction_read_only')) != 'on':
                raise RuntimeError('PLAN_MUST_BE_READ_ONLY')
            if mode == 'receipt':
                marker = session.get(AuditEntry, MARKER_ID)
                if marker is not None and (str(marker.organization_id) != ORG or marker.action != AUDIT_ACTION
                        or marker.request_id != OPERATION or marker.result != 'SUCCESS' or marker.details.get('status') != 'APPLIED'):
                    raise RuntimeError('AUDIT_MARKER_MISMATCH')
                if marker is None:
                    result = None
                else:
                    keys = ('work', 'completed_work', 'submissions', 'reviews', 'treasure_drops')
                    summary = public_summary(build_plan(session))
                    observed = [{'ordinal': row['ordinal'], 'counts': {k: row['counts'][k] for k in keys}}
                                for row in summary['accounts']]
                    result = {'marker': marker.details, 'observed_after_commit': observed}
            else:
                result = public_summary(build_plan(session))
        else:
            result = apply_reset(session, fingerprint, backup_digest=backup_digest)
    print(json.dumps(result))
except Exception as exc:
    # Include only fixed guard messages, or a SQLSTATE, never SQL parameters.
    safe = str(exc) if type(exc) in (ValueError, RuntimeError) else ''
    import re
    if not re.fullmatch(r'[A-Za-z][A-Za-z _.-]{2,120}', safe):
        safe = type(exc).__name__
        state = getattr(getattr(exc, 'orig', None), 'sqlstate', None)
        if state and re.fullmatch('[A-Z0-9]{5}', state):
            safe += '_' + state
    print('TESTER_RESET_REFUSED=' + safe, file=sys.stderr)
    sys.exit(1)
"""


def guard_live(package):
    from canary_schema_upgrade import env_values, read_file, run

    require(sys.platform == "linux" and os.geteuid() == 0 and socket.gethostname() == "journey-next-staging", "HOST")
    active = ROOT / "releases" / (RELEASE + "-course-workspace")
    require(ROOT.resolve() == ROOT and (ROOT / "current").is_symlink()
            and (ROOT / "current").resolve(strict=True) == active and active.resolve() == active, "RELEASE_PATH")
    receipt = json.loads(read_file(active / "activation-receipt.json"))
    require(receipt.get("status") == "PASS" and receipt.get("release") == RELEASE
            and receipt.get("schema") == SCHEMA and receipt.get("package_run_id") == "46489301393", "RELEASE_RECEIPT")
    prepared = json.loads(read_file(active / "schema-upgrade-prepared.json"))
    manifest = prepared["manifest"]
    require(manifest["candidate"] == RELEASE and manifest["images"] == IMAGES and manifest["database"] == DB
            and manifest["migrations"] == {"from": SCHEMA, "to": SCHEMA}, "DEPLOYED_MANIFEST")
    for name in ("secrets/migration.env", "secrets/volcengine-rds-ca.pem"):
        file = active / name
        require(hashlib.sha256(read_file(file)).hexdigest() == prepared["hashes"].get(name), "RELEASE_CONFIG_CHANGED")
    migrator_env = active / "secrets/migration.env"
    require(stat.S_IMODE(migrator_env.stat().st_mode) == 0o600, "MIGRATOR_ENV_MODE")
    values = env_values(read_file(migrator_env))
    db_url = urlsplit(values["DATABASE_URL"])
    require(db_url.scheme == "postgresql+psycopg" and db_url.path == "/" + DB and db_url.hostname
            and db_url.username == "journey_next_migrator" and values["APP_RELEASE"] == RELEASE
            and values["FEISHU_LEARNER_ORGANIZATION_ID"] == ORG and values["FEISHU_APP_ID"], "MIGRATOR_SCOPE")
    names = run(["docker", "ps", "-a", "--filter", "label=com.docker.compose.project=" + PROJECT,
                 "--format", "{{.Names}}"]).decode().splitlines()
    require(set(names) == {PROJECT + "-api-1", PROJECT + "-web-1"}, "COMPOSE_SERVICES")
    for service in ("api", "web"):
        inspected = json.loads(run(["docker", "inspect", PROJECT + "-" + service + "-1"]))[0]
        require(inspected["Image"] == IMAGES[service] and inspected["Config"]["Labels"]["com.docker.compose.service"] == service
                and inspected["State"]["Running"] and inspected["State"]["Health"]["Status"] == "healthy"
                and "APP_RELEASE=" + RELEASE in inspected["Config"]["Env"], "LIVE_SERVICE_VERSION")
    return active, manifest


def invoke_db(package, env_file, network, mode, fingerprint="", backup_digest=""):
    location = "live" if network == "host" else "restore"
    active = ROOT / "releases" / (RELEASE + "-course-workspace")
    if location == "live":
        require(env_file == active / "secrets/migration.env", "LIVE_ENV_PATH")
    else:
        require(network == "journey-schema-restore-" + RELEASE[:12] and env_file.name == "restore.env", "RESTORE_PATH")
    args = ["docker", "run", "--rm", "--network", network, "--env-file", str(env_file),
            "-v", f"{package / 'deploy'}:/opt/tester_reset/deploy:ro", "-e",
            "PYTHONPATH=/opt/tester_reset:/app/apps/api:/app/apps/worker:/app"]
    if location == "live":
        args += ["-v", f"{active / 'secrets/volcengine-rds-ca.pem'}:/run/secrets/volcengine-rds-ca.pem:ro"]
    if mode in {"plan", "receipt"}:
        args += ["-e", "PGOPTIONS=-c default_transaction_read_only=on"]
    prefix = f"DB={DB!r}\nSCHEMA={SCHEMA!r}\nRELEASE={RELEASE!r}\nORG={ORG!r}\n"
    result = subprocess.run(args + [IMAGES["api"], "python", "-c", prefix + DB_ENTRY, mode, location, fingerprint, backup_digest],
                            capture_output=True, timeout=240)
    if result.returncode:
        for line in result.stderr.decode(errors="replace").splitlines():
            if re.fullmatch(r"TESTER_RESET_REFUSED=[A-Za-z][A-Za-z0-9 _.-]{1,125}", line):
                raise RuntimeError(location.upper() + "_" + line)
        raise RuntimeError(location.upper() + "_DATABASE_PROGRAM_FAILED")
    return json.loads(result.stdout)


def verified_backup(package, active, manifest, key, run_id, attempt, fingerprint):
    import canary_schema_upgrade as schema
    from disk_space import check_space
    from restore_backup import restore_verified_backup, stable_file_digest

    class Backup(schema.Upgrade):
        def verify_base(self):
            guard_live(package)

        def verify_prepared(self):
            require(self.new == active and self.manifest == manifest, "BACKUP_SCOPE")

        def recover_incomplete_backup(self):
            require(not self.backup.exists() and not self.backup.is_symlink(), "BACKUP_ALREADY_EXISTS")

        def restore_encrypt_migrate(self, before, dump, encrypted, verify, backup_key):
            # This is the SHA of the actual restored plaintext. The production
            # operation below records the independently verified encrypted SHA.
            self.rehearsal_digest = stable_file_digest(dump, schema.require)
            restore_verified_backup(self, before, dump, encrypted, verify, backup_key, schema)

        def validate_restored_database(self, network, restore_env):
            before = invoke_db(package, restore_env, network, "plan")
            require(before["fingerprint"] == fingerprint, "SNAPSHOT_SCOPE_CHANGED")
            self.rehearsal_result = invoke_db(package, restore_env, network, "apply", fingerprint, self.rehearsal_digest)
            require(self.rehearsal_result["status"] == "APPLIED", "RESTORE_REHEARSAL_NOT_APPLIED")

    backup = Backup(manifest, package)
    backup.new = active
    backup.backup = ROOT / "backups" / f"tester-exploration-20261201-{run_id}-{attempt}"
    require(backup.backup.parent.resolve(strict=True) == ROOT / "backups", "BACKUP_PARENT")
    require(not backup.backup.exists() and not backup.backup.is_symlink(), "BACKUP_ALREADY_EXISTS")
    size_code = ("from journey_api.db import engine; from sqlalchemy import text; "
                 "c=engine.connect(); print(c.scalar(text('SELECT pg_database_size(current_database())')))")
    size = int(backup.docker_api("secrets/migration.env", "python", "-c", size_code, read_only=True))
    require(size > 0, "DATABASE_SIZE")
    with redirect_stdout(sys.stderr):
        check_space("RESTORE", max(2 * 1024**3, 4 * size + 512 * 1024**2))
        try:
            backup.backup_migrate(key)
        finally:
            # A pg_dump failure may precede the release helper's own cleanup.
            for name in ("canary.dump", "verify.dump"):
                local = backup.backup / name
                if local.exists() and not local.is_symlink() and local.resolve() == local:
                    local.unlink()
    receipt = json.loads(schema.read_file(backup.backup / "backup-receipt.json"))
    sha = stable_file_digest(backup.backup / "canary.dump.enc", schema.require)
    require(receipt == {"candidate": RELEASE, "migration": SCHEMA, "backup_sha256": sha,
                        "restore": "PASS", "production_migration_applied": False}, "BACKUP_RECEIPT")
    schema.write_new(backup.backup / "tester-rehearsal.json", json.dumps({
        "fingerprint": fingerprint, "backup_digest": sha, "rehearsal": "PASS",
    }, sort_keys=True).encode())
    return sha, backup.rehearsal_result


def verify_previous_backup(result):
    from canary_schema_upgrade import read_file
    from restore_backup import stable_file_digest

    sha = result["backup_digest"]
    require(re.fullmatch(r"[0-9a-f]{64}", sha), "AUDIT_BACKUP_DIGEST")
    for record in (ROOT / "backups").glob("tester-exploration-20261201-*/tester-rehearsal.json"):
        if not re.fullmatch(r"tester-exploration-20261201-[1-9][0-9]{5,19}-[1-9][0-9]{0,3}", record.parent.name):
            continue
        rehearsal = json.loads(read_file(record))
        if rehearsal == {"fingerprint": result["fingerprint"], "backup_digest": sha, "rehearsal": "PASS"}:
            require(stable_file_digest(record.with_name("canary.dump.enc"), require) == sha, "AUDIT_BACKUP_CHANGED")
            return
    raise RuntimeError("AUDIT_BACKUP_MISSING")


def committed_receipt(observation, expected, status):
    require(isinstance(observation, dict) and isinstance(observation.get("marker"), dict), "COMMITTED_AUDIT_NOT_FOUND")
    marker = observation["marker"]
    observed = observation["observed_after_commit"]
    require(marker["status"] == "APPLIED" and marker["fingerprint"] == expected["fingerprint"]
            and marker["backup_digest"] == expected["backup_digest"] and marker["accounts"] == expected["accounts"]
            and sorted(row["ordinal"] for row in marker["accounts"]) == [1, 2]
            and sorted(row["ordinal"] for row in observed) == [1, 2], "COMMITTED_AUDIT_MISMATCH")
    return {**marker, "status": status, "observed_after_commit": observed,
            "release": RELEASE, "restore": "PASS", "rehearsal": "PASS"}


def remote(package, mode, fingerprint, backup_key, run_id, attempt):
    import fcntl

    check_parameters(mode, fingerprint, backup_key, run_id, attempt)
    require(socket.gethostname() == "journey-next-staging" and ROOT.resolve(strict=True) == ROOT, "HOST_SCOPE")
    descriptor = os.open(ROOT / ".schema-upgrade.lock", os.O_RDWR | os.O_NOFOLLOW)
    with os.fdopen(descriptor, "r+") as lock:
        fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
        active, manifest = guard_live(package)
        migration_env = active / "secrets/migration.env"
        if mode == "plan":
            return invoke_db(package, migration_env, "host", "plan")
        previous = invoke_db(package, migration_env, "host", "receipt")
        if previous:
            verify_previous_backup(previous["marker"])
            return committed_receipt(previous, previous["marker"], "ALREADY_APPLIED")
        before = invoke_db(package, migration_env, "host", "plan")
        require(before["fingerprint"] == fingerprint, "LIVE_SCOPE_CHANGED")
        backup_sha, rehearsal = verified_backup(package, active, manifest, backup_key, run_id, attempt, fingerprint)
        guard_live(package)
        result = invoke_db(package, migration_env, "host", "apply", fingerprint, backup_sha)
        require(result["status"] in {"APPLIED", "ALREADY_APPLIED"} and result["fingerprint"] == fingerprint
                and result["backup_digest"] == backup_sha and result["accounts"] == rehearsal["accounts"]
                and result["counts"] == rehearsal["counts"], "COMMITTED_RESULT_REQUIRES_RECONCILIATION")
        # The previous container and its transaction have exited. Query the
        # immutable marker and current counts in a fresh read-only snapshot.
        observation = invoke_db(package, migration_env, "host", "receipt")
        return committed_receipt(observation, result, result["status"])


def render():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("mode", choices=("plan", "apply"))
    parser.add_argument("--fingerprint", default="")
    options = parser.parse_args()
    key = os.environ["WP15_BACKUP_KEY"] if options.mode == "apply" else ""
    parameters = (options.mode, options.fingerprint, key, os.environ["GITHUB_RUN_ID"], os.environ["GITHUB_RUN_ATTEMPT"])
    check_parameters(*parameters)
    repo = Path(__file__).resolve().parents[2]
    sources = {target: base64.b64encode((repo / source).read_bytes()).decode() for target, source in SOURCES.items()}
    # Keep the encrypted-backup credential only in the protected SSH stdin; no
    # source, secret, or learner evidence is written to the SSH output.
    print("import base64, json, os, re, sys, tempfile\nfrom pathlib import Path\nos.umask(0o077)")
    print("files =", repr(sources))
    print("parameters =", repr(parameters))
    print("""
with tempfile.TemporaryDirectory(prefix='journey-tester-reset-') as directory:
    root = Path(directory)
    for name, source in files.items():
        target = root / name
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_bytes(base64.b64decode(source, validate=True))
        target.chmod(0o644)
    # The only directory mounted into the non-root API process contains two
    # reviewed Python modules; the enclosing host temp directory remains private.
    (root / 'deploy').chmod(0o755)
    (root / 'deploy/tester_exploration_reset').chmod(0o755)
    sys.path.insert(0, directory)
    import host
    try:
        print(json.dumps(host.remote(root, *parameters), sort_keys=True), flush=True)
    except Exception as error:
        reason = str(error)
        if not isinstance(error, RuntimeError) or not re.fullmatch('[A-Za-z][A-Za-z0-9_ =.:/-]{1,155}', reason):
            reason = type(error).__name__
        print('TESTER_RESET_FAILED=' + reason, file=sys.stderr)
        sys.exit(1)
""")


if __name__ == "__main__":
    render()
