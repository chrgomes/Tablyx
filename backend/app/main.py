from fastapi import FastAPI
from fastapi.middleware.cors import CORSMiddleware
from sqlalchemy import text

from app.core.config import get_settings
from app.core.db import engine
from app.core.errors import install_error_handlers
from app.modules.audit.router import router as audit_router
from app.modules.auth.router import router as auth_router
from app.modules.devices.router import router as devices_router
from app.modules.employees.router import router as employees_router
from app.modules.locations.router import router as locations_router
from app.modules.menu.router import router as menu_router
from app.modules.orders.router import router as orders_router
from app.modules.payments.router import router as payments_router
from app.modules.tables.router import router as tables_router
from app.modules.tenants.router import router as tenants_router


def create_app() -> FastAPI:
    s = get_settings()
    app = FastAPI(
        title="Restaurant POS Platform API", version="0.2.0",
        docs_url=f"{s.api_prefix}/docs" if s.environment != "production" else None,
        openapi_url=f"{s.api_prefix}/openapi.json",
    )
    app.add_middleware(CORSMiddleware, allow_origins=s.cors_origins, allow_credentials=True,
                       allow_methods=["*"], allow_headers=["Authorization", "Content-Type"])

    @app.middleware("http")
    async def security_headers(request, call_next):  # noqa: ANN001
        response = await call_next(request)
        response.headers.setdefault("X-Content-Type-Options", "nosniff")
        response.headers.setdefault("X-Frame-Options", "DENY")
        response.headers.setdefault("Referrer-Policy", "no-referrer")
        response.headers.setdefault("Cache-Control", "no-store")
        if s.cookie_secure:
            response.headers.setdefault("Strict-Transport-Security", "max-age=63072000; includeSubDomains")
        return response

    install_error_handlers(app)
    for r in (auth_router, tenants_router, locations_router, employees_router, devices_router, menu_router,
              tables_router, orders_router, payments_router, audit_router):
        app.include_router(r, prefix=s.api_prefix)

    @app.get(f"{s.api_prefix}/health", tags=["health"])
    def health():
        with engine.connect() as c:
            c.execute(text("SELECT 1"))
        return {"status": "ok"}

    return app


app = create_app()
