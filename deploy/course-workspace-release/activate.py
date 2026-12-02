"""Activate the reviewed learner and administrator release against the live course workspace."""
import json
import re

from dynamic_release import Activation, SECRET_FILES, PACKAGE_FILES
from dynamic_release import event, execute
from canary_schema_upgrade import COPY_FILES, ENV_FILES, ROOT, Upgrade, read_file, require
from grant_runtime import TABLE_ACCESS


PRIOR_API = PRIOR_WEB = "ae089fa08f256cd59293d77b71a60b3cb204a567"
BASE_PACKAGE_RUN = "46489301393"
BASE_IMAGES = {
    "api": "sha256:bc317858530683d569205e314de9fbb8c8424cfcc0a6528c3c391f507c9a8273",
    "web": "sha256:e7b072b9a800623b1496d561619c90b1c8bea35e4a89ed9173207cead8787f28",
}


class CourseWorkspaceActivation(Activation):
    base_api = base_web = "49eaf7eb4ee93b11b99aff519a2f59e283f3c636"
    source_schema = "0065_submit_completion_source"
    target_schema = "0072_academy_homework_notices"
    new_tables = tuple(TABLE_ACCESS)
    api_env_overrides = {"EXPLORATION_UNLOCK_ON_SUBMISSION": "true", "EXPLORATION_MANUAL_REVIEW_ONLY": "true",
                         "EXPLORATION_SUBMIT_TO_COMPLETE": "false"}
    seeds_curriculum = False
    in_flight_sql = (
        "select (" + Activation.in_flight_sql + ") + (select count(*) from exploration_self_checks "
        "where status = 'RUNNING' and created_at >= current_timestamp - interval '10 minutes')"
    )
    protected_endpoints = (*Activation.protected_endpoints, "/api/review-native/course-workspace",
                           "/api/review-native/experience/permissions", "/api/learner/profile",
                           "/api/review-native/academy-homework", "/api/learner/academy-homework",
                           "/api/learner/notifications")

    def __init__(self, manifest, package):
        Upgrade.__init__(self, manifest, package)
        self.base = ROOT / "releases" / (self.base_api + "-course-workspace")
        require(manifest["base_release"] == self.base.as_posix()
                and manifest["base_candidate"] == manifest["base_web_candidate"] == self.base_api, "BASE_PATH")
        require(manifest.get("schema_version") == 4
                and manifest["migrations"] == {"from": self.source_schema, "to": self.target_schema}, "SCHEMA_PIN")
        require(manifest["database"] == "journey_next_canary_20260901_c72fea5", "DATABASE_PIN")
        require(re.fullmatch(r"[0-9a-f]{40}", manifest["candidate"]) and manifest["candidate"] != self.base_api, "CANDIDATE")
        require(re.fullmatch(r"[0-9]+", manifest["package_run_id"]), "PACKAGE_RUN")
        self.new = ROOT / "releases" / (manifest["candidate"] + "-course-workspace")
        self.backup = ROOT / "backups" / ("course-workspace-" + manifest["candidate"])

        receipt = json.loads(read_file(self.base / "activation-receipt.json"))
        prepared = json.loads(read_file(self.base / "schema-upgrade-prepared.json"))
        previous = prepared["manifest"]
        require(receipt.get("status") == "PASS" and receipt.get("release") == self.base_api
                and receipt.get("schema") == self.source_schema and receipt.get("package_run_id") == BASE_PACKAGE_RUN
                and receipt.get("previous_api_release") == PRIOR_API and receipt.get("previous_web_release") == PRIOR_WEB
                and receipt.get("existing_business_rows_preserved") is True and receipt.get("old_assignments_unchanged") is True
                and receipt.get("database_schema_changed") is False
                and receipt.get("other_containers_unchanged") is True, "BASE_ACTIVATION_RECEIPT")
        require(previous["candidate"] == self.base_api and previous["package_run_id"] == receipt["package_run_id"]
                and previous["base_candidate"] == PRIOR_API and previous["base_web_candidate"] == PRIOR_WEB
                and previous["database"] == manifest["database"]
                and previous["migrations"] == {"from": self.source_schema, "to": self.source_schema}
                and previous["images"] == {**BASE_IMAGES, "dbrestore": manifest["images"]["dbrestore"]},
                "BASE_PREPARED_MANIFEST")
        require(manifest["old_images"] == {}, "OLD_IMAGE_OVERRIDE")
        manifest["old_images"] = {name: previous["images"][name] for name in ("api", "web")}
        require(all(re.fullmatch(r"sha256:[0-9a-f]{64}", image) for image in self.old_images.values()), "OLD_IMAGE_ID")
        self.base_hashes = prepared["hashes"]
        required = set(COPY_FILES + ENV_FILES + PACKAGE_FILES) | set(SECRET_FILES.values()) | {"secrets/migration.env"}
        require(required <= self.base_hashes.keys(), "BASE_CONFIGURATION_PROOF")
        require(all((name in required or re.fullmatch(r"secrets/[A-Za-z0-9_.-]+", name))
                    and re.fullmatch(r"[0-9a-f]{64}", value)
                    for name, value in self.base_hashes.items()), "BASE_CONFIGURATION_PATH")
        self.verify_base_configuration()

    def verify_login_configuration(self):
        super().verify_login_configuration()
        probe = """
import os
from journey_api.config import get_settings
from journey_api.main import app
from journey_api.novice_economy import mall_exchange_available
from journey_api.content_assets import CHUNK_SIZE
from journey_api.video_limits import MAX_VIDEO_SIZE
settings = get_settings()
assert settings.app_env == 'production' and mall_exchange_available() is False
assert settings.exploration_unlock_on_submission and settings.exploration_manual_review_only
assert os.environ['EXPLORATION_SUBMIT_TO_COMPLETE'] == 'false'
assert CHUNK_SIZE == 2 * 1024**2 and MAX_VIDEO_SIZE == 2 * 1024**3
paths = app.openapi()["paths"]
for path in ("/api/v1/ops/course-workspace", "/api/v1/me/course-workspace",
             "/api/v1/ops/academy-homework", "/api/v1/me/academy-homework",
             "/api/v1/me/notifications", "/api/v1/review-admin/account-reset/accounts",
             "/api/v1/review-admin/content-assets", "/api/v1/ops/experience/permissions",
             "/api/v1/me/novice/wallet", "/api/v1/me/profile/exchange"):
    assert path in paths
print("COURSE_RUNTIME_READY")
"""
        require(self.docker_api("secrets/api.env", "python", "-c", probe, read_only=True).strip()
                == b"COURSE_RUNTIME_READY", "COURSE_RUNTIME_CONFIG")
        event("PRODUCTION_MALL_EXCHANGE_DISABLED_VERIFIED")


if __name__ == "__main__":
    execute(CourseWorkspaceActivation)
