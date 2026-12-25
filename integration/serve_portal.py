"""Serve the original compiled React UI and backend on a single HTTPS origin."""
import os
from pathlib import Path
from fastapi.staticfiles import StaticFiles
from backend.main import app_factory
from starlette.middleware.trustedhost import TrustedHostMiddleware
app=app_factory()
app.add_middleware(TrustedHostMiddleware,allowed_hosts=["localhost"])
# Explicitly prevent direct use of the original mock resource API in laptop mode.
@app.middleware("http")
async def no_mock_runtime(request,call_next):
    from starlette.responses import JSONResponse
    path=request.url.path
    if path.startswith("/api/v1/") and not (path.startswith(("/api/v1/portal/","/api/v1/auth/","/api/v1/account/","/api/v1/admin/users/","/api/v1/dockerfiles/")) or path in {"/api/v1/admin/users","/api/v1/dockerfiles"}):
        return JSONResponse({"error":{"code":"live_provider_not_enabled","message":"This operation is not available in the local runtime."}},status_code=503)
    return await call_next(request)
app.mount("/",StaticFiles(directory=Path(__file__).resolve().parents[1]/"frontend"/"dist-portal",html=True),name="portal-static")
