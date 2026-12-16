from contextlib import ExitStack, asynccontextmanager
import logging
import json
import re
import time
import uuid

from fastapi import FastAPI, Request
from fastapi.exceptions import RequestValidationError
from fastapi.responses import JSONResponse
from starlette.middleware.trustedhost import TrustedHostMiddleware

from journey_api.novice_routes import router as novice_router
from journey_api.exploration_routes import router as exploration_router
from journey_api.config import get_settings
from journey_api.ai_self_check_routes import router as ai_self_check_router
from journey_api.learner_notification_routes import router as learner_notification_router
from journey_api.learner_notification_routes import assignment_router as learner_assignment_destination_router
from journey_api.content_routes import router as content_router
from journey_api.controlled_task_routes import router as controlled_task_router
from journey_api.construction_module_routes import router as construction_module_router
from journey_api.errors import ApiError
from journey_api.identity_routes import router as identity_router
from journey_api.next_stage_review_routes import router as next_stage_review_router
from journey_api.outcome_routes import router as outcome_router
from journey_api.ops_routes import router as ops_router
from journey_api.oauth_routes import router as oauth_router
from journey_api.phone_auth_routes import router as phone_auth_router
from journey_api.review_routes import router as review_router
from journey_api.review_admin_routes import router as review_admin_router
from journey_api.account_reset_routes import router as account_reset_router
from journey_api.review_bulk_access import router as review_bulk_router
from journey_api.routes import router
from journey_api.submission_routes import router as submission_router

settings = get_settings()
logging.basicConfig(level=logging.INFO, format="%(message)s")
logger = logging.getLogger("journey_api")
REQUEST_ID_PATTERN = re.compile(r"^[A-Za-z0-9._:-]{1,100}$")

@asynccontextmanager
async def lifespan(app):
    from journey_api.directory_cache import start_worker
    from journey_api.mall_exchange_worker import start_exchange_worker
    from journey_api.academy_results import start_results_worker

    with ExitStack() as shutdown:
        shutdown.callback(start_worker(settings))
        shutdown.callback(start_exchange_worker(settings))
        shutdown.callback(start_results_worker(settings))
        yield


docs_enabled = settings.app_env in {"local", "test"}
app = FastAPI(
    lifespan=lifespan,
    title="Muchen Journey vNext API",
    version="0.2.0-local",
    docs_url="/docs" if docs_enabled else None,
    redoc_url=None,
    openapi_url="/openapi.json" if docs_enabled else None,
)
app.add_middleware(TrustedHostMiddleware, allowed_hosts=settings.allowed_hosts)


@app.middleware("http")
async def request_context(request: Request, call_next):
    started = time.monotonic()
    supplied_request_id = request.headers.get("X-Request-ID", "")
    request_id = (
        supplied_request_id
        if REQUEST_ID_PATTERN.fullmatch(supplied_request_id)
        else f"req_{uuid.uuid4().hex}"
    )
    request.state.request_id = request_id
    response = await call_next(request)
    response.headers["X-Request-ID"] = request_id
    response.headers["X-Content-Type-Options"] = "nosniff"
    response.headers["Referrer-Policy"] = "no-referrer"
    response.headers["Cache-Control"] = "no-store"
    route = request.scope.get("route")
    route_path = getattr(route, "path", "UNMATCHED")
    logger.info(
        json.dumps(
            {
                "service": "api",
                "event": "http.request",
                "release": settings.app_release,
                "request_id": request_id,
                "method": request.method,
                "route": route_path,
                "status": response.status_code,
                "duration_ms": round((time.monotonic() - started) * 1000),
            },
            separators=(",", ":"),
            sort_keys=True,
        )
    )
    return response


@app.exception_handler(ApiError)
async def api_error_handler(request: Request, exc: ApiError) -> JSONResponse:
    retry_after = exc.details.get("retry_after_seconds")
    headers = {}
    if exc.status_code == 429 and isinstance(retry_after, int) and retry_after > 0:
        headers["Retry-After"] = str(retry_after)
    identity_return_to = getattr(request.state, "identity_return_to", None)
    if identity_return_to in {"/review", "/ops", "/content", "/app"}:
        headers["X-Identity-Return-To"] = identity_return_to
    return JSONResponse(
        status_code=exc.status_code,
        headers=headers or None,
        content={
            "error": {
                "code": exc.code,
                "message": exc.message,
                "details": exc.details,
                "retryable": exc.retryable,
            },
            "request_id": getattr(request.state, "request_id", "req_unknown"),
        },
    )


@app.exception_handler(RequestValidationError)
async def validation_error_handler(request: Request, exc: RequestValidationError) -> JSONResponse:
    safe_details = [{"location": list(item["loc"]), "type": item["type"]} for item in exc.errors()]
    return JSONResponse(
        status_code=422,
        content={
            "error": {
                "code": "VALIDATION_FAILED",
                "message": "请求内容不符合合同。",
                "details": {"fields": safe_details},
                "retryable": False,
            },
            "request_id": getattr(request.state, "request_id", "req_unknown"),
        },
    )


app.include_router(router)
app.include_router(ai_self_check_router)
app.include_router(learner_notification_router)
app.include_router(learner_assignment_destination_router)
app.include_router(submission_router)
app.include_router(identity_router)
app.include_router(next_stage_review_router)
app.include_router(review_router)
app.include_router(review_admin_router)
app.include_router(account_reset_router)
app.include_router(review_bulk_router)
app.include_router(outcome_router)
app.include_router(ops_router)
app.include_router(oauth_router)
app.include_router(phone_auth_router)
app.include_router(content_router)
app.include_router(controlled_task_router)
app.include_router(construction_module_router)

app.include_router(novice_router)
app.include_router(exploration_router)
from journey_api.medal_routes import router as medal_router
app.include_router(medal_router)
from journey_api.publication_routes import router as publication_router
app.include_router(publication_router)

from journey_api.community_routes import router as community_router
app.include_router(community_router)
from journey_api.learner_knowledge import router as learner_knowledge_router
app.include_router(learner_knowledge_router)
from journey_api.academy_routes import admin_router as academy_admin_router, learner_router as academy_learner_router
app.include_router(academy_admin_router)
app.include_router(academy_learner_router)
from journey_api.guild_routes import router as guild_router
app.include_router(guild_router)
from journey_api.management_access_routes import router as management_access_router
from journey_api.course_workspace_routes import router as course_workspace_router
from journey_api.academy_homework_routes import router as academy_homework_router
from journey_api.academy_homework_files import router as academy_homework_files_router
from journey_api.content_assets import router as content_assets_router
app.include_router(management_access_router)
app.include_router(course_workspace_router)
from journey_api.course_completion_reviews import router as course_completions_router
app.include_router(course_completions_router)
app.include_router(academy_homework_router)
from journey_api.academy_results import router as academy_results_router
app.include_router(academy_results_router)
app.include_router(academy_homework_files_router)
from journey_api.course_link_time import router as course_link_time_router
app.include_router(course_link_time_router)
app.include_router(content_assets_router)
from journey_api.bilibili_episodes import router as bilibili_episodes_router
app.include_router(bilibili_episodes_router)

from journey_api.academy_bilibili import router as academy_bilibili_router
app.include_router(academy_bilibili_router)
