"""Publish Academy grade synchronization without changing production points settings."""
import json
import re

from dynamic_release import Activation, SECRET_FILES, PACKAGE_FILES, event, execute
from canary_schema_upgrade import COPY_FILES, ENV_FILES, ROOT, Upgrade, env_values, read_file, require

BASE = "aafa77bee610ffbd0bd2634c1971585bfed82219"
PRIOR = "67564a67fc7cb69e6807f45d700ac3f528954842"
BASE_BUILD = "48119639860"
SCHEMA = "0073_mall_exchange_delivery"
RESTORE = "ghcr.io/muchenai/muchen-journey-vnext-dbrestore@sha256:1517ffbd8fdf7c4946535604bfa8df5299456b7749e5396c0edcbb345fe76d6a"


class AcademyResultsActivation(Activation):
    base_api = base_web = BASE
    source_schema = target_schema = SCHEMA
    new_tables = ()
    seeds_curriculum = False
    api_env_overrides = {
        "ACADEMY_RESULTS_ENABLED": "true",
        "ACADEMY_RESULTS_BASE_TOKEN": "PzBTbrdvGarzSHskX1wcCkapnHb",
        "ACADEMY_RESULTS_TABLE_ID": "tblvmXuBnR6TKb0V",
    }
    protected_endpoints = (*Activation.protected_endpoints,
        "/api/review-native/academy-results", "/api/review-native/academy-homework",
        "/api/review-native/course-workspace", "/api/learner/profile")

    def __init__(self, manifest, package):
        Upgrade.__init__(self, manifest, package)
        self.base = ROOT / "releases" / (BASE + "-feishu-points-enabled")
        require(self.current() == self.base, "CURRENT_CHANGED")
        require(manifest["base_release"] == self.base.as_posix()
                and manifest["base_candidate"] == manifest["base_web_candidate"] == BASE, "BASE_PATH")
        require(manifest.get("schema_version") == 4
                and manifest["migrations"] == {"from": SCHEMA, "to": SCHEMA}, "SCHEMA_PIN")
        require(manifest["database"] == "journey_next_canary_20260901_c72fea5", "DATABASE_PIN")
        require(manifest["images"]["dbrestore"] == RESTORE and manifest["old_images"] == {}, "IMAGE_PIN")
        require(re.fullmatch(r"[0-9a-f]{40}", manifest["candidate"])
                and manifest["candidate"] != BASE, "CANDIDATE")
        require(re.fullmatch(r"[0-9]+", manifest["package_run_id"]), "PACKAGE_RUN")
        self.new = ROOT / "releases" / (manifest["candidate"] + "-academy-results")
        self.backup = ROOT / "backups" / ("academy-results-" + manifest["candidate"])
        receipt = json.loads(read_file(self.base / "activation-receipt.json"))
        prepared = json.loads(read_file(self.base / "schema-upgrade-prepared.json"))
        previous = prepared["manifest"]
        require(receipt.get("status") == "PASS" and receipt.get("release") == BASE
                and receipt.get("schema") == SCHEMA and receipt.get("package_run_id") == BASE_BUILD
                and receipt.get("previous_api_release") == receipt.get("previous_web_release") == PRIOR
                and receipt.get("database_schema_changed") is False
                and all(receipt.get(k) is True for k in ("existing_business_rows_preserved",
                    "old_assignments_unchanged", "other_containers_unchanged")), "BASE_ACTIVATION_RECEIPT")
        require(previous["candidate"] == BASE and previous["package_run_id"] == BASE_BUILD
                and previous["base_candidate"] == previous["base_web_candidate"] == PRIOR
                and previous["database"] == manifest["database"]
                and previous["migrations"] == manifest["migrations"]
                and previous["images"]["dbrestore"] == RESTORE
                and previous.get("exchange_enabled") is True, "BASE_PREPARED_MANIFEST")
        manifest["old_images"] = {name: previous["images"][name] for name in ("api", "web")}
        require(all(re.fullmatch(r"sha256:[0-9a-f]{64}", image)
                    for image in self.old_images.values()), "OLD_IMAGE_ID")
        self.base_hashes = prepared["hashes"]
        required = set(COPY_FILES + ENV_FILES + PACKAGE_FILES) | set(SECRET_FILES.values()) | {"secrets/migration.env"}
        require(required <= self.base_hashes.keys(), "BASE_CONFIGURATION_PROOF")
        require(all((name in required or re.fullmatch(r"secrets/[A-Za-z0-9_.-]+", name))
                    and re.fullmatch(r"[0-9a-f]{64}", value)
                    for name, value in self.base_hashes.items()), "BASE_CONFIGURATION_PATH")
        self.verify_base_configuration()

    def verify_login_configuration(self):
        super().verify_login_configuration()
        # The inherited staging routine compares the entire Compose configuration;
        # this explicit comparison additionally proves every points setting is retained.
        before = env_values(read_file(self.base / "secrets/api.env"))
        after = env_values(read_file(self.new / "secrets/api.env"))
        require({k: v for k, v in before.items() if k.startswith("FEISHU_MALL_")} ==
                {k: v for k, v in after.items() if k.startswith("FEISHU_MALL_")}, "POINTS_CONFIG_CHANGED")
        probe = """
from journey_api.config import get_settings
from journey_api.academy_results import read_results, results_gateway
from journey_api.novice_economy import mall_exchange_mode
s = get_settings()
assert s.academy_results_enabled and s.feishu_app_id and s.feishu_app_secret
assert mall_exchange_mode(s.feishu_learner_organization_id, s) == 'company'
# Read only: no synchronization, submissions, review decisions or points writes.
read_results(s, results_gateway(s))
print('ACADEMY_READ_AND_POINTS_CONFIG_VERIFIED')
"""
        require(self.docker_api("secrets/api.env", "python", "-c", probe, read_only=True).strip()
                == b"ACADEMY_READ_AND_POINTS_CONFIG_VERIFIED", "ACADEMY_READ_PREFLIGHT")
        event("ACADEMY_READ_AND_POINTS_CONFIG_VERIFIED")


if __name__ == "__main__":
    execute(AcademyResultsActivation)
