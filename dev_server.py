"""Local development server: an HTTP adapter over ``mdr_core``.

Run with: ``python dev_server.py``

Modes:
  LOCAL_MODE=true  (default)  No AWS calls. Simulated responses; state in MDR_STATE_FILE
                              (default .mdr-state.json in the project root).
  LOCAL_MODE=false            Calls the real AWS account with the local default
                              credentials. Same business code as the Lambda handlers.

Network exposure:
  - Binds 127.0.0.1:3001 by default (MDR_DEV_HOST / MDR_DEV_PORT to change).
  - The API has no authentication. A non-loopback MDR_DEV_HOST prints a warning in
    LOCAL_MODE and is refused when LOCAL_MODE=false, because then anyone who can reach
    the port could deploy to, or delete from, the AWS account behind your credentials.
  - CORS allows only MDR_ALLOWED_ORIGINS (default http://localhost:5173); "*" is rejected.

Every route comes from ``mdr_core.contract.api_contract.API_CONTRACT`` under ``/api``.
"""

from __future__ import annotations

import asyncio
import os
import platform
import sys
import threading

# Fix Windows asyncio issues with ProactorEventLoop
if platform.system() == "Windows":
    asyncio.set_event_loop_policy(asyncio.WindowsSelectorEventLoopPolicy())

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

# The wizard's cleanup step works locally; the Lambda keeps it disabled.
os.environ.setdefault("MDR_ENABLE_DESTRUCTIVE_API", "true")

from fastapi import FastAPI, Request  # noqa: E402
from fastapi.middleware.cors import CORSMiddleware  # noqa: E402
from fastapi.responses import JSONResponse  # noqa: E402

from mdr_core import logging as mdr_logging  # noqa: E402
from mdr_core.config import Settings  # noqa: E402
from mdr_core.contract.api_contract import API_CONTRACT  # noqa: E402
from mdr_core.errors import ConfigError  # noqa: E402
from mdr_core.http.router import HttpRequest, dispatch  # noqa: E402
from mdr_core.runtime import Runtime, build_runtime  # noqa: E402
from mdr_core.services import OPERATIONS  # noqa: E402

API_PREFIX = "/api"


def run_in_background(fn, *args) -> None:
    """Long-running work (P4 ASR, cleanup) runs off the request path."""
    threading.Thread(target=fn, args=args, daemon=True, name=f"mdr-{getattr(fn, '__name__', 'job')}").start()


def check_bind(settings: Settings) -> None:
    if settings.dev_host_is_loopback:
        return
    if not settings.local_mode:
        raise ConfigError(
            f"拒绝在非回环地址 {settings.dev_host} 上以 LOCAL_MODE=false 启动：本服务没有认证，"
            "可访问该端口的任何人都能操作本机凭证对应的 AWS 账户。请使用 127.0.0.1 并通过 SSH 端口转发访问。")


def make_endpoint(runtime: Runtime):
    async def endpoint(request: Request) -> JSONResponse:
        body = await request.body()
        req = HttpRequest(
            method=request.method,
            path=request.url.path[len(API_PREFIX):],
            query=dict(request.query_params),
            body=body,
            headers=dict(request.headers),
        )
        # dispatch is synchronous and may wait on CloudFormation; keep the event loop free.
        resp = await asyncio.to_thread(dispatch, req, handlers=OPERATIONS, runtime=runtime)
        return JSONResponse(content=resp.body, status_code=resp.status, headers=resp.headers)

    return endpoint


def create_app(settings: Settings | None = None, runtime: Runtime | None = None) -> FastAPI:
    mdr_logging.configure()
    settings = settings or Settings.from_env()
    runtime = runtime or build_runtime(settings, background=run_in_background)

    app = FastAPI(title="MDR Tool Local Dev Server", docs_url=None, redoc_url=None, openapi_url=None)
    app.add_middleware(
        CORSMiddleware,
        allow_origins=list(settings.dev_allowed_origins),
        allow_methods=["GET", "POST", "OPTIONS"],
        allow_headers=["Content-Type", "Authorization"],
    )
    endpoint = make_endpoint(runtime)
    for route in API_CONTRACT:  # static paths precede parameter paths in the contract
        app.add_api_route(f"{API_PREFIX}{route.path}", endpoint, methods=[route.method], name=route.operation)
    app.state.settings = settings
    app.state.runtime = runtime
    return app


app = create_app()


def main() -> None:
    import uvicorn

    settings: Settings = app.state.settings
    check_bind(settings)
    mode_label = "LOCAL (no AWS needed)" if settings.local_mode else "CLOUD (real AWS)"
    print("=" * 60)
    print(f"  MDR Tool Dev Server  [{mode_label}]")
    print(f"  http://{settings.dev_host}:{settings.dev_port}{API_PREFIX}/...")
    print(f"  CORS origins: {', '.join(settings.dev_allowed_origins)}")
    print(f"  State file  : {settings.state_file}")
    if not settings.dev_host_is_loopback:
        print(f"  WARNING: listening on non-loopback address {settings.dev_host} without authentication.")
    if not settings.local_mode:
        try:
            identity = app.state.runtime.aws.client("sts", target_account=False).get_caller_identity()
            print(f"  AWS Account : {identity['Account']}")
        except Exception as exc:  # noqa: BLE001
            print(f"  WARNING: AWS credentials error ({type(exc).__name__})")
    print("=" * 60)
    uvicorn.run(app, host=settings.dev_host, port=settings.dev_port)


if __name__ == "__main__":
    main()
