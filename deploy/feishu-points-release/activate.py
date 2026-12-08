"""Activate the points release from its pinned predecessor or its staged disabled build."""
import hashlib
import json
import os
from pathlib import Path
import re
import socket
import subprocess
import sys
import tempfile

import dynamic_release as shared
from canary_schema_upgrade import COPY_FILES, ENV_FILES, ROOT, Upgrade, env_values, read_file, require, write_new
from dynamic_release import Activation, PACKAGE_FILES, SECRET_FILES, event


BASE = "5349b0f47d84f9029f6e4a838bf1b07477fee79b"
BEFORE_BASE = "49eaf7eb4ee93b11b99aff519a2f59e283f3c636"
BASE_BUILD = "46894748870"
PRIOR_LIVE = "9a9d515d8b8aca8dad6126742782c1f044653cb0"
LIVE = "67564a67fc7cb69e6807f45d700ac3f528954842"
LIVE_BUILD = "47532836844"
LIVE_TRANSPORT = {"api": "sha256:613b10054ecf36e1de8c1032a133f3fe1b871285202d88de894cc6e5626a8500",
                  "web": "sha256:cf47eb545711dcfa8c5686037e63ce5041147dd8214231f003b30c0182b27672"}
SOURCE = "0072_academy_homework_notices"
TARGET = "0073_mall_exchange_delivery"
DATABASE = "journey_next_canary_20260901_c72fea5"
RESTORE_IMAGE = "ghcr.io/muchenai/muchen-journey-vnext-dbrestore@sha256:1517ffbd8fdf7c4946535604bfa8df5299456b7749e5396c0edcbb345fe76d6a"
BASE_TRANSPORT = {"api": "sha256:cecf5864bac3439d8c5fd4b71122112bac9fb5c556431de07deafd2657073086",
                  "web": "sha256:1268e56a1504a6f6c2f5f3025c64f7ef08a079e835ebffdcfebb52bdbe1a680d"}
WRITER_TARGET = "aa02c2e5018dd979599bedd1e0c896acd578d87be9be4c03695e02a9b4961ee6"
INTAKE_TABLE = "tbleEg4BUYjcFuMz"
SUMMARY_TABLE = "tblINj0L802kUsEb"
WRITER_KEYS = ("feishu_mall_app_id", "feishu_mall_app_secret", "feishu_mall_base_token", "feishu_mall_table_id")


def api_overrides(enabled, writer):
    require(type(enabled) is bool, "MALL_MODE_REQUIRED")
    require(set(writer) == (set(WRITER_KEYS) if enabled else set()), "MALL_WRITER_CONFIGURATION")
    result = {"FEISHU_MALL_EXCHANGE_ENABLED": str(enabled).lower()}
    if enabled:
        app, secret, base, table = (writer[key] for key in WRITER_KEYS)
        # Each value is a single literal Compose/Docker env-file atom.
        require(all(isinstance(v, str) for v in writer.values())
                and re.fullmatch(r"cli_[A-Za-z0-9]+", app)
                and re.fullmatch(r"[a-zA-Z0-9_.-]{16,256}", secret)
                and re.fullmatch(r"[A-Za-z0-9]{1,128}", base)
                and re.fullmatch(r"tbl[A-Za-z0-9]{1,125}", table), "MALL_WRITER_CONFIGURATION")
        binding = hashlib.sha256("\0".join((app, base, table)).encode()).hexdigest()
        require(binding == WRITER_TARGET and table == INTAKE_TABLE, "MALL_TARGET_CHANGED")
        result.update((key.upper(), value) for key, value in writer.items())
        result["FEISHU_MALL_SUMMARY_TABLE_ID"] = SUMMARY_TABLE
    return result


class PointsActivation(Activation):
    seeds_curriculum = False
    source_schema, target_schema = SOURCE, TARGET
    new_tables = ("mall_exchange_deliveries",)
    in_flight_sql = ("select (" + Activation.in_flight_sql + ") + (select count(*) from exploration_self_checks "
                     "where status = 'RUNNING' and created_at >= current_timestamp - interval '10 minutes')")
    protected_endpoints = (*Activation.protected_endpoints, "/api/learner/profile", "/api/learner/notifications",
                           "/api/review-native/course-workspace", "/api/review-native/experience/permissions")

    def __init__(self, manifest, package, writer):
        Upgrade.__init__(self, manifest, package)
        self.enabled = manifest.get("exchange_enabled")
        self.api_env_overrides = api_overrides(self.enabled, writer)
        self.mode = "enabled" if self.enabled else "disabled"
        self.restore_acl_on_rollback = None
        candidate, build = manifest["candidate"], manifest["package_run_id"]
        require(re.fullmatch(r"[0-9a-f]{40}", candidate) and candidate not in (BASE, LIVE), "CANDIDATE")
        require(re.fullmatch(r"[0-9]+", build), "PACKAGE_RUN")
        original = ROOT / "releases" / (BASE + "-course-workspace")
        live = ROOT / "releases" / (LIVE + "-feishu-points-enabled")
        disabled = ROOT / "releases" / (candidate + "-feishu-points")
        enabled = disabled.with_name(disabled.name + "-enabled")
        pinned_base = manifest["base_candidate"]
        source_path, source_schema = (live, TARGET) if pinned_base == LIVE else (original, SOURCE)
        require(manifest.get("schema_version") == 4 and manifest["base_release"] == source_path.as_posix()
                and manifest["base_web_candidate"] == pinned_base and pinned_base in (BASE, LIVE), "BASE_PATH")
        require(manifest["database"] == DATABASE and manifest["migrations"] == {"from": source_schema, "to": TARGET},
                "SCHEMA_OR_DATABASE_PIN")
        require(manifest["images"]["dbrestore"] == RESTORE_IMAGE and manifest["old_images"] == {}, "IMAGE_PIN")
        current = self.current()
        self.new = enabled if self.enabled else disabled
        self.already_active = current == self.new
        require(current == source_path or current == disabled or self.already_active, "CURRENT_CHANGED")
        self.base_enabled = current in (live, enabled)
        self.base = current
        self.backup = ROOT / "backups" / ("feishu-points-" + candidate + "-" + self.mode)
        self.base_api = self.base_web = pinned_base if current == source_path else candidate
        receipt = json.loads(read_file(current / "activation-receipt.json"))
        prepared = json.loads(read_file(current / "schema-upgrade-prepared.json"))
        previous = prepared["manifest"]
        expected_build = {original: BASE_BUILD, live: LIVE_BUILD}.get(current, build)
        expected_schema = SOURCE if current == original else TARGET
        require(receipt.get("status") == "PASS" and receipt.get("release") == self.base_api
                and receipt.get("schema") == expected_schema and receipt.get("package_run_id") == expected_build
                and all(receipt.get(key) is True for key in ("existing_business_rows_preserved", "old_assignments_unchanged",
                                                            "other_containers_unchanged")), "BASE_ACTIVATION_RECEIPT")
        require(previous["candidate"] == self.base_api and previous["package_run_id"] == expected_build
                and previous["database"] == DATABASE and previous["images"]["dbrestore"] == RESTORE_IMAGE
                and previous["migrations"]["to"] == expected_schema, "BASE_PREPARED_MANIFEST")
        if current == source_path:
            previous_candidate, previous_schema = ((PRIOR_LIVE, TARGET) if current == live else
                                                    (BEFORE_BASE, "0065_submit_completion_source"))
            transport = LIVE_TRANSPORT if current == live else BASE_TRANSPORT
            require(all(previous["archives"][key]["config_digest"] == ref for key, ref in transport.items()),
                    "BASE_TRANSPORT_IMAGE")
            if current == live:
                require(previous.get("exchange_enabled") is True, "BASE_POINTS_MODE")
        else:
            require(previous.get("exchange_enabled") is self.base_enabled
                    and previous.get("registry_images") == manifest["registry_images"]
                    and previous["archives"] == manifest["archives"], "STAGED_CANDIDATE_BINDING")
            previous_candidate, previous_schema = pinned_base, source_schema
            if self.base_enabled and previous["base_candidate"] == candidate:
                previous_candidate, previous_schema = candidate, TARGET
        if current != original:
            self.source_schema, self.new_tables = TARGET, ()
        require(previous["base_candidate"] == previous["base_web_candidate"] == previous_candidate
                and receipt["previous_api_release"] == receipt["previous_web_release"] == previous_candidate
                and previous["migrations"]["from"] == previous_schema
                and receipt["database_schema_changed"] is (previous_schema != expected_schema), "BASE_HISTORY")
        manifest.update(base_candidate=self.base_api, base_web_candidate=self.base_web, base_release=current.as_posix(),
                        migrations={"from": self.source_schema, "to": TARGET})
        manifest["old_images"] = {name: previous["images"][name] for name in ("api", "web")}
        require(all(re.fullmatch(r"sha256:[0-9a-f]{64}", ref) for ref in self.old_images.values()), "BASE_IMAGES")
        self.base_hashes = prepared["hashes"]
        required = set(COPY_FILES + ENV_FILES + PACKAGE_FILES) | set(SECRET_FILES.values()) | {"secrets/migration.env"}
        require(required <= self.base_hashes.keys() and all(
            (name in required or re.fullmatch(r"secrets/[A-Za-z0-9_.-]+", name)) and re.fullmatch(r"[0-9a-f]{64}", value)
            for name, value in self.base_hashes.items()), "BASE_CONFIGURATION_PROOF")
        self.verify_base_configuration()
        if current != original:
            actual_env = env_values(read_file(current / "secrets/api.env"))
            require(actual_env.get("FEISHU_MALL_EXCHANGE_ENABLED") == str(self.base_enabled).lower(), "BASE_POINTS_MODE")
            if self.already_active:
                require(actual_env.get("FEISHU_MALL_SUMMARY_TABLE_ID", "") == (SUMMARY_TABLE if self.enabled else ""),
                        "BASE_SUMMARY_TARGET")

    def verify_base(self):
        super().verify_base()
        for row in self.containers({name: {ref} for name, ref in self.old_images.items()}):
            service = row["Config"]["Labels"]["com.docker.compose.service"]
            require(row["Image"] == self.old_images[service], "BASE_LIVE_IMAGE")

    def verify_company_target(self):
        # Use the live, receipt-verified OAuth configuration and the new image before creating
        # a release directory. A corrected permission or credential can retry this same build.
        raw = shared.add_env(read_file(self.base / "secrets/api.env"), self.api_env_overrides)
        with tempfile.TemporaryDirectory(prefix="mall-probe-", dir=self.package) as temp:
            path = Path(temp) / "api.env"
            write_new(path, raw)
            args = ["docker", "run", "--rm", "--network", "host", "--env-file", str(path),
                    "-e", "PGOPTIONS=-c default_transaction_read_only=on"]
            mounts = [(self.base / name, "/run/secrets/" + key) for key, name in SECRET_FILES.items()]
            mounts.extend([(self.base / "secrets/volcengine-rds-ca.pem", "/run/secrets/volcengine-rds-ca.pem"),
                           (self.package / "mall_preflight.py", "/tmp/mall_preflight.py")])
            for source, destination in mounts:
                args.extend(["-v", f"{source}:{destination}:ro"])
            try:
                result = subprocess.run(args + [self.images["api"], "python", "/tmp/mall_preflight.py"],
                                        timeout=240, capture_output=True)
            except subprocess.TimeoutExpired:
                raise shared.UpgradeError("MALL_PREFLIGHT_TIMEOUT") from None
        status = result.stdout.strip()
        if result.returncode:
            # The provider's free text and any Python stderr remain private.
            category = status.decode("ascii") if re.fullmatch(rb"MALL_[A-Z0-9_]{1,64}", status) else "MALL_PREFLIGHT_FAILED"
            raise shared.UpgradeError(category)
        require(status == b"MALL_TARGET_AND_COMPANY_MEMBER_VERIFIED", "MALL_PREFLIGHT")
        event("MALL_TARGET_AND_COMPANY_MEMBER_VERIFIED")

    def verify_login_configuration(self):
        super().verify_login_configuration()
        probe = """
from journey_api.config import get_settings
from journey_api.main import app
from journey_api.novice_economy import mall_exchange_mode
s = get_settings()
assert s.app_env == 'production' and s.exploration_unlock_on_submission and s.exploration_manual_review_only
assert '/api/v1/me/profile/exchange' in app.openapi()['paths']
print(mall_exchange_mode(s.feishu_learner_organization_id, s))
"""
        probe += "\nassert (s.feishu_mall_summary_table_id or '') == " + repr(SUMMARY_TABLE if self.enabled else "")
        expected = b"company" if self.enabled else b"closed"
        require(self.docker_api("secrets/api.env", "python", "-c", probe, read_only=True).strip() == expected,
                "MALL_RUNTIME_MODE")
        event("MALL_PENDING_REQUESTS_CONFIGURED" if self.enabled else "MALL_EXCHANGE_CLOSED")

    def validate_restored_database(self, network, restore_env):
        super().validate_restored_database(network, restore_env)
        shared.run(["docker", "run", "--rm", "--network", network, "--env-file", str(restore_env),
                    "-v", f"{self.package / 'grant_runtime.py'}:/tmp/grant_runtime.py:ro", self.images["api"],
                    "python", "/tmp/grant_runtime.py", self.mode, "restore"])
        event("MALL_RUNTIME_GRANTS_REHEARSED")

    def run_grants(self, mode):
        return shared.run(["docker", "run", "--rm", "--network", "host", "--env-file", str(self.new / "secrets/migration.env"),
                           "-v", f"{self.new / 'secrets/volcengine-rds-ca.pem'}:/run/secrets/volcengine-rds-ca.pem:ro",
                           "-v", f"{self.new / 'grant_runtime.py'}:/tmp/grant_runtime.py:ro", self.images["api"],
                           "python", "/tmp/grant_runtime.py", mode])

    def configure_grants(self):
        self.run_grants("verify-enabled" if self.base_enabled else "disabled")
        if self.enabled != self.base_enabled:
            # Restore the predecessor's verified ACL if the switch fails before new business writes.
            self.restore_acl_on_rollback = "enabled" if self.base_enabled else "rollback"
            self.run_grants("enabled" if self.enabled else "rollback")

    def up(self, path):
        if path == self.base and self.restore_acl_on_rollback:
            # The shared guard calls up(base) only before candidate startup or after proving
            # no business writes. All forward-fix branches call up(new) and retain the grants.
            try:
                self.run_grants(self.restore_acl_on_rollback)
            finally:
                super().up(path)
                if self.current() != path:
                    self.pointer(path)
            return
        super().up(path)

    def docker_api(self, env_file, *args, read_only=False, timeout=300):
        if env_file == "secrets/migration.env" and args == ("python", "/tmp/grant_runtime.py") and not read_only:
            return self.configure_grants()
        return super().docker_api(env_file, *args, read_only=read_only, timeout=timeout)

    def verify_runtime_schema(self):
        if self.source_schema == TARGET:
            # Same-schema releases verify the predecessor ACL before changing runtime mode.
            self.configure_grants()
        super().verify_runtime_schema()
        if self.enabled:
            probe = """
from sqlalchemy import select, text
from journey_api.config import get_settings
from journey_api.db import SessionLocal
from journey_api.mall_exchange_delivery import target_hash
from journey_api.management_access_models import MallExchangeDelivery as D, MallPointExchange as E
s = get_settings()
with SessionLocal() as session:
    session.execute(text('SET TRANSACTION READ ONLY'))
    mismatched = select(D.exchange_id).join(E, E.id == D.exchange_id).where(D.status == 'pending',
        (D.target_hash != target_hash(s)) | (E.organization_id != s.feishu_learner_organization_id)).limit(1)
    assert session.scalar(mismatched) is None
print('MALL_PENDING_TARGET_VERIFIED')
"""
            require(self.docker_api("secrets/api.env", "python", "-c", probe, read_only=True).strip()
                    == b"MALL_PENDING_TARGET_VERIFIED", "MALL_PENDING_TARGET_CHANGED")


def main():
    import fcntl
    from restore_backup import install_safe_command_reporting
    require(sys.platform == "linux" and os.geteuid() == 0 and socket.gethostname() == "journey-next-staging"
            and ROOT.resolve() == ROOT, "UNEXPECTED_HOST")
    os.umask(0o077)
    install_safe_command_reporting(shared)
    package = Path(__file__).resolve().parent
    manifest = json.loads(read_file(package / "manifest.json"))
    raw = sys.stdin.buffer.read(16_385)
    require(len(raw) <= 16_384, "PAYLOAD_SIZE")
    payload = json.loads(raw)
    migration_password, backup_key = payload.pop("migration_password"), payload.pop("backup_key")
    lock_fd = os.open(ROOT / ".schema-upgrade.lock", os.O_RDWR | os.O_CREAT | os.O_NOFOLLOW, 0o600)
    with os.fdopen(lock_fd, "w") as lock:
        fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
        app = PointsActivation(manifest, package, payload)
        if app.already_active:
            app.images.update(app.old_images)
            app.verify_base()
            app.verify_login_configuration()
            event("RELEASE_ALREADY_ACTIVE")
            return
        app.protected_runtime = shared.protected_containers()
        event("VERIFY_AND_IMPORT_OFFLINE_IMAGES")
        app.import_images()
        if app.enabled:
            app.verify_company_target()
        event("STAGE_EXISTING_PRODUCTION_CONFIGURATION")
        app.stage(migration_password)
        app.verify_login_configuration()
        app.verify_restore_space()
        event("BACKUP_AND_PROVE_RESTORE")
        app.backup_migrate(backup_key)
        app.activate()
        event("RELEASE_COMPLETE")


if __name__ == "__main__":
    try:
        main()
    except (Exception, KeyboardInterrupt) as exc:
        category = str(exc) if isinstance(exc, (shared.UpgradeError, shared.DiskSpaceError)) else type(exc).__name__
        print(json.dumps({"result": "STOP", "category": category, "do_not_retry_blindly": True}), flush=True)
        raise SystemExit(1)
