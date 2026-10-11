"""Admin-only Greenhouse integration endpoints. Credentials are write-only."""

from datetime import datetime

from fastapi import APIRouter, Depends, Response
from pydantic import BaseModel, Field
from sqlalchemy.orm import Session

from app.api.deps import OrgContext, require_role
from app.db.dependencies import get_db
from app.services import job_service
from app.services.greenhouse import service

router = APIRouter(prefix="/orgs/{org_id}/greenhouse", tags=["Greenhouse"])


class Connect(BaseModel):
    client_id: str = Field(min_length=1, max_length=200)
    client_secret: str = Field(min_length=1, max_length=500)
    sub_user_id: str | None = Field(default=None, max_length=20)  # optional Harvest `sub` user


class Settings(BaseModel):
    push_enabled: bool | None = None
    push_user_id: str | None = Field(default=None, max_length=20)


class Status(BaseModel):
    connected: bool
    hint: str | None = None  # last 4 characters of the secret only
    sub_user_id: str | None = None
    status: str | None = None
    last_sync_at: datetime | None = None
    last_error: str | None = None
    last_stats: dict | None = None
    mapped_jobs: int = 0
    push_enabled: bool = False
    push_user_id: str | None = None
    last_push_error: str | None = None


class CreateRole(BaseModel):
    name: str | None = Field(default=None, max_length=100)
    experience_level: str = Field(min_length=1, max_length=50)
    experience_required_years: int = Field(ge=0, le=60)


class MapJob(BaseModel):
    role_id: int | None = None
    create_role: CreateRole | None = None


class SyncJob(BaseModel):
    id: int
    status: str
    error: str | None = None
    result: dict | None = None

    model_config = {"from_attributes": True}


@router.get("", response_model=Status)
def get_status(org_id: int, ctx: OrgContext = Depends(require_role()), db: Session = Depends(get_db)):
    return service.status(db, ctx.org_id)


@router.put("", response_model=Status)
def connect(org_id: int, body: Connect, ctx: OrgContext = Depends(require_role()), db: Session = Depends(get_db)):
    return service.connect(db, ctx, body.client_id, body.client_secret, body.sub_user_id)


@router.delete("", response_model=Status)
def disconnect(org_id: int, ctx: OrgContext = Depends(require_role()), db: Session = Depends(get_db)):
    return service.disconnect(db, ctx)


@router.patch("/settings", response_model=Status)
def update_settings(
    org_id: int, body: Settings, ctx: OrgContext = Depends(require_role()), db: Session = Depends(get_db)
):
    return service.update_settings(
        db, ctx, body.push_enabled, body.push_user_id, "push_user_id" in body.model_fields_set
    )


@router.get("/jobs")
def list_jobs(org_id: int, ctx: OrgContext = Depends(require_role()), db: Session = Depends(get_db)):
    return {"jobs": service.list_jobs(db, ctx)}


@router.get("/mappings")
def list_mappings(org_id: int, ctx: OrgContext = Depends(require_role()), db: Session = Depends(get_db)):
    return {"mappings": service.list_maps(db, ctx)}


@router.put("/jobs/{gh_job_id}/mapping")
def map_job(
    org_id: int, gh_job_id: str, body: MapJob,
    ctx: OrgContext = Depends(require_role()), db: Session = Depends(get_db),
):
    from app.core.errors import Invalid

    if (body.role_id is None) == (body.create_role is None):
        raise Invalid("Send either role_id or create_role", "bad_mapping")
    return service.map_job(
        db, ctx, gh_job_id, body.role_id, body.create_role.model_dump() if body.create_role else None
    )


@router.delete("/jobs/{gh_job_id}/mapping", status_code=204)
def unmap_job(org_id: int, gh_job_id: str, ctx: OrgContext = Depends(require_role()), db: Session = Depends(get_db)):
    service.unmap_job(db, ctx, gh_job_id)
    return Response(status_code=204)


@router.post("/sync", status_code=202, response_model=SyncJob)
def sync_now(org_id: int, ctx: OrgContext = Depends(require_role()), db: Session = Depends(get_db)):
    job = service.request_sync(db, ctx)
    db.refresh(job)
    return job


@router.get("/sync", response_model=SyncJob | None)
def latest_sync(org_id: int, ctx: OrgContext = Depends(require_role()), db: Session = Depends(get_db)):
    return job_service.latest(db, ctx.org_id, service.SYNC_KIND, "org", ctx.org_id)
