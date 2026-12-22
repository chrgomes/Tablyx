import asyncio
from contextlib import asynccontextmanager

from fastapi import FastAPI
from fastapi.middleware.cors import CORSMiddleware
from sqlalchemy import text

from app.core.config import get_settings
from app.core.db import engine
from app.core.errors import install_error_handlers
from app.modules.analytics.manage import router as analytics_manage_router
from app.modules.analytics.router import router as analytics_router
from app.modules.audit.router import router as audit_router
from app.modules.auth.router import router as auth_router
from app.modules.catering.public import router as catering_public_router
from app.modules.catering.router import router as catering_router
from app.modules.customers.router import router as customers_router
from app.modules.devices.router import router as devices_router
from app.modules.employees.router import router as employees_router
from app.modules.inventory.router import router as inventory_router
from app.modules.kitchen.cloudprint import router as cloudprint_router
from app.modules.kitchen.realtime import hub
from app.modules.kitchen.router import router as kitchen_router
from app.modules.locations.router import router as locations_router
from app.modules.menu.router import router as menu_router
from app.modules.online import jobs as online_jobs
from app.modules.online.public import router as public_router
from app.modules.online.router import router as online_router
from app.modules.offline.router import public_router as receipts_public_router
from app.modules.offline.router import router as offline_router
from app.modules.stops.router import router as stops_router
from app.modules.display.router import router as display_router
from app.modules.giftcards.router import router as giftcards_router
from app.modules.orders.router import router as orders_router
from app.modules.payments.router import router as payments_router
from app.modules.platform.auth import router as platform_auth_router
from app.modules.platform.billing_admin import router as billing_admin_router
from app.modules.platform.billing_stripe import router as billing_webhook_router
from app.modules.platform.feedback import router as feedback_router
from app.modules.platform.invites import public_router as invites_public_router
from app.modules.platform.invites import router as invites_router
from app.modules.platform.reports import router as reports_router
from app.modules.platform.router import router as platform_router
from app.modules.platform.subscription import router as subscription_router
from app.modules.platform.support import portal as support_portal_router
from app.modules.platform.support import router as support_router
from app.modules.staff.router import router as staff_router
from app.modules.tables.router import router as tables_router
from app.modules.tenants.router import router as tenants_router


@asynccontextmanager
async def lifespan(_app: FastAPI):  # noqa: ANN201
    task = asyncio.create_task(online_jobs.loop()) if online_jobs.enabled() else None
    yield
    if task is not None:
        task.cancel()
    await hub.stop()


def create_app() -> FastAPI:
    s = get_settings()
    app = FastAPI(
        title="Restaurant POS Platform API", version="0.4.0", lifespan=lifespan,
        docs_url=f"{s.api_prefix}/docs" if s.environment != "production" else None,
        openapi_url=f"{s.api_prefix}/openapi.json",
    )
    app.add_middleware(CORSMiddleware, allow_origins=s.cors_origins, allow_credentials=True,
                       allow_methods=["*"],
                       allow_headers=["Authorization", "Content-Type", "X-Table-Session", "X-Support-Page"])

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
              tables_router, orders_router, payments_router, kitchen_router, cloudprint_router, audit_router,
              online_router, public_router, catering_router, catering_public_router, inventory_router,
              customers_router, staff_router, analytics_router,
              analytics_manage_router, platform_auth_router, platform_router, subscription_router, invites_router,
              billing_admin_router, billing_webhook_router,
              invites_public_router, feedback_router, support_router, support_portal_router, reports_router,
              offline_router, stops_router, receipts_public_router, display_router, giftcards_router):
        app.include_router(r, prefix=s.api_prefix)

    @app.get(f"{s.api_prefix}/health", tags=["health"])
    def health():
        with engine.connect() as c:
            c.execute(text("SELECT 1"))
        return {"status": "ok"}

    return app


app = create_app()
