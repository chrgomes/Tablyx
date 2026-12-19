"""Feedback from the restaurant apps (Phase 8a.1): the "Send feedback" button in the admin app and on the POS. Messages
land in the platform portal (the restaurant's page and the Feedback list). The restaurant cannot read them back."""
from typing import Annotated

from fastapi import APIRouter, Depends
from pydantic import Field, StringConstraints

from app.core.deps import Ctx, get_ctx
from app.core.errors import Forbidden
from app.core.ratelimit import feedback_limiter
from app.core.schemas import Schema
from app.models import TenantFeedback

router = APIRouter(tags=["feedback"])


class FeedbackIn(Schema):
    message: Annotated[str, StringConstraints(strip_whitespace=True, min_length=3, max_length=4000)]
    page: str | None = Field(default=None, max_length=300)  # the app path it was sent from


@router.post("/feedback", status_code=201)
def send_feedback(body: FeedbackIn, ctx: Ctx = Depends(get_ctx)):
    p = ctx.principal
    if p.employee is None:  # kitchen screens and boards have no person to answer
        raise Forbidden("Send feedback from the admin app or the POS", code="feedback_needs_person")
    feedback_limiter.hit(str(p.employee_id))
    e = p.employee
    f = TenantFeedback(tenant_id=ctx.tenant_id, employee_id=e.id, app="pos" if p.scope == "pos" else "admin",
                       author_name=e.display_name or f"{e.first_name} {e.last_name}".strip(), page=body.page,
                       message=body.message)
    ctx.db.add(f)
    ctx.db.flush()
    ctx.db.refresh(f)
    out = {"id": f.id, "created_at": f.created_at}
    ctx.db.commit()
    return out
