from datetime import datetime, timedelta, timezone
import logging
import os
from uuid import UUID, uuid4

from fastapi import APIRouter, BackgroundTasks, Depends, Header, HTTPException, status, Response
from sqlalchemy import and_, or_, select, update
from sqlalchemy.orm import Session
from app.agents.workflow import run_campaign
from app.agents import workflow
from app.agents.workflow import CampaignRunError
from app.agents.definitions import AGENT_DEFINITIONS
from app.auth import get_current_user
from app.database import get_db
from app.models.restaurant import Campaign, MenuCategory, MenuItem, Restaurant
from app.models.user import User
from app.schemas.campaign import CampaignCreate, CampaignRead

router = APIRouter(prefix="/campaigns", tags=["campaigns"])
logger = logging.getLogger(__name__)
RUN_LEASE_TIMEOUT = timedelta(minutes=15)

def campaign_payload(campaign: Campaign, restaurant_name: str):
    data = CampaignRead.model_validate(campaign).model_dump()
    data["restaurant_name"] = restaurant_name
    return data

def restaurant_context(restaurant: Restaurant, db: Session):
    context = {key: getattr(restaurant, key) for key in ("name", "restaurant_type", "description", "location", "website", "social_links", "preferred_language", "target_audience", "brand_tone", "marketing_goals")}
    categories = db.scalars(select(MenuCategory).where(MenuCategory.restaurant_id == restaurant.id).order_by(MenuCategory.sort_order)).all()
    items = db.scalars(select(MenuItem).where(MenuItem.restaurant_id == restaurant.id)).all()
    context["menu"] = [{"category": category.name, "items": [{"name": item.name, "description": item.description, "price": item.price, "currency": item.currency} for item in items if item.category_id == category.id and item.available]} for category in categories]
    return context

def execute_and_save(campaign: Campaign, restaurant: Restaurant, db: Session, failed_agent_only: bool = False):
    request_data = {key: getattr(campaign, key) for key in ("name", "objective", "target_audience", "budget", "start_date", "end_date")}
    requested_provider = (os.getenv("AI_PROVIDER") or ("openai" if os.getenv("OPENAI_API_KEY", "").strip() else "mock")).strip().lower()

    def checkpoint(outputs, progress):
        campaign.agent_outputs = outputs
        campaign.workflow_progress = progress
        campaign.run_started_at = datetime.now(timezone.utc)
        db.commit()

    try:
        provider = workflow.get_provider()
        campaign.provider = provider.name
        campaign.mode = provider.mode
        db.commit()
        result = run_campaign(
            restaurant_context(restaurant, db),
            request_data,
            provider=provider,
            resume_outputs=campaign.agent_outputs or {},
            prior_progress=campaign.workflow_progress or [],
            on_checkpoint=checkpoint,
            retry_failed_agent=failed_agent_only,
        )
    except CampaignRunError as exc:
        campaign.status = "failed"
        campaign.provider = exc.provider
        campaign.mode = exc.mode
        campaign.workflow_progress = exc.progress
        campaign.agent_outputs = exc.outputs
        campaign.qa_feedback = {}
        campaign.run_started_at = None
        db.commit()
        db.refresh(campaign)
        detail = {"message": str(exc), "campaign_id": campaign.id, "failed_agent": exc.agent}
        if exc.category:
            detail["category"] = exc.category
        if exc.diagnostic:
            detail["diagnostic"] = exc.diagnostic
        raise HTTPException(status_code=502, detail=detail) from exc
    except RuntimeError as exc:
        # Provider configuration errors are safe to expose; never include request headers or credentials.
        campaign.status = "failed"
        selected_provider = requested_provider if requested_provider in {"gemini", "openai", "mock"} else "unknown"
        campaign.provider = selected_provider
        campaign.mode = "live" if selected_provider in {"gemini", "openai"} else selected_provider
        campaign.workflow_progress = [{"agent": "Provider Configuration", "status": "failed", "error": str(exc)}]
        campaign.agent_outputs = {}
        campaign.qa_feedback = {}
        campaign.run_started_at = None
        db.commit()
        db.refresh(campaign)
        raise HTTPException(status_code=503, detail={"message": str(exc), "campaign_id": campaign.id, "failed_agent": "Provider Configuration"}) from exc
    except Exception as exc:
        # Keep unexpected workflow failures actionable in campaign history while
        # avoiding raw provider exception text, which may echo request data or keys.
        logger.error("Campaign execution failed unexpectedly campaign_id=%s exception_type=%s", campaign.id, type(exc).__name__)
        campaign.status = "failed"
        selected_provider = requested_provider if requested_provider in {"gemini", "openai", "mock"} else "unknown"
        campaign.provider = selected_provider
        campaign.mode = "live" if selected_provider in {"gemini", "openai"} else selected_provider
        campaign.workflow_progress = [{
            "agent": "Campaign Execution",
            "status": "failed",
            "error": "Campaign execution failed unexpectedly. Check backend logs and retry.",
        }]
        campaign.agent_outputs = campaign.agent_outputs or {}
        campaign.qa_feedback = {}
        campaign.run_started_at = None
        db.commit()
        db.refresh(campaign)
        raise HTTPException(status_code=502, detail={
            "code": "campaign_execution_failed",
            "message": "Campaign execution failed unexpectedly. Check backend logs and retry.",
            "campaign_id": campaign.id,
            "failed_agent": "Campaign Execution",
        }) from None
    campaign.status = result["status"]
    campaign.provider = result["provider"]
    campaign.mode = result["mode"]
    campaign.workflow_progress = result["progress"]
    campaign.agent_outputs = result["outputs"]
    campaign.qa_feedback = result["qa_feedback"]
    campaign.run_started_at = None
    db.commit()
    db.refresh(campaign)
    return campaign_payload(campaign, restaurant.name)


def execute_campaign_job(campaign_id: int, bind, failed_agent_only: bool = False) -> None:
    """Run a persisted campaign after the API has returned; checkpoints survive worker restarts."""
    db = Session(bind=bind, autoflush=False, autocommit=False)
    try:
        row = db.execute(select(Campaign, Restaurant).join(Restaurant).where(Campaign.id == campaign_id)).first()
        if row:
            execute_and_save(row[0], row[1], db, failed_agent_only=failed_agent_only)
    except HTTPException:
        # execute_and_save persists structured failure state before raising for synchronous callers.
        pass
    finally:
        db.close()

@router.get("", response_model=list[CampaignRead])
def list_campaigns(db: Session = Depends(get_db), user: User = Depends(get_current_user)):
    rows = db.execute(
        select(Campaign, Restaurant.name)
        .join(Restaurant, Campaign.restaurant_id == Restaurant.id)
        .where(Campaign.owner_user_id == user.id, Restaurant.owner_user_id == user.id)
        .order_by(Campaign.created_at.desc())
    ).all()
    return [campaign_payload(c, name) for c, name in rows]

@router.post("", response_model=CampaignRead, status_code=status.HTTP_201_CREATED)
def create_campaign(payload: CampaignCreate, x_campaign_run_id: str | None = Header(default=None), db: Session = Depends(get_db), user: User = Depends(get_current_user)):
    restaurant = db.scalar(select(Restaurant).where(Restaurant.id == payload.restaurant_id, Restaurant.owner_user_id == user.id))
    if not restaurant:
        raise HTTPException(status_code=404, detail="Restaurant not found")
    try:
        run_id = str(UUID(x_campaign_run_id)) if x_campaign_run_id else str(uuid4())
    except ValueError as exc:
        raise HTTPException(status_code=400, detail="X-Campaign-Run-Id must be a valid UUID.") from exc
    campaign = Campaign(**payload.model_dump(), owner_user_id=user.id, status="running", provider="mock", mode="mock", run_id=run_id, run_started_at=datetime.now(timezone.utc))
    db.add(campaign); db.commit(); db.refresh(campaign)
    return execute_and_save(campaign, restaurant, db)


@router.post("/async", response_model=CampaignRead, status_code=status.HTTP_202_ACCEPTED)
def create_campaign_async(payload: CampaignCreate, background_tasks: BackgroundTasks, x_campaign_run_id: str | None = Header(default=None), db: Session = Depends(get_db), user: User = Depends(get_current_user)):
    restaurant = db.scalar(select(Restaurant).where(Restaurant.id == payload.restaurant_id, Restaurant.owner_user_id == user.id))
    if not restaurant:
        raise HTTPException(status_code=404, detail="Restaurant not found")
    try:
        run_id = str(UUID(x_campaign_run_id)) if x_campaign_run_id else str(uuid4())
    except ValueError as exc:
        raise HTTPException(status_code=400, detail="X-Campaign-Run-Id must be a valid UUID.") from exc
    campaign = Campaign(**payload.model_dump(), owner_user_id=user.id, status="running", provider="mock", mode="mock", run_id=run_id, run_started_at=datetime.now(timezone.utc))
    db.add(campaign)
    db.commit()
    db.refresh(campaign)
    background_tasks.add_task(execute_campaign_job, campaign.id, db.get_bind())
    return campaign_payload(campaign, restaurant.name)

@router.post("/{campaign_id}/retry", response_model=CampaignRead)
def retry_campaign(campaign_id: int, failed_agent_only: bool = False, db: Session = Depends(get_db), user: User = Depends(get_current_user)):
    row = db.execute(select(Campaign, Restaurant).join(Restaurant).where(Campaign.id == campaign_id, Campaign.owner_user_id == user.id, Restaurant.owner_user_id == user.id)).first()
    if not row:
        raise HTTPException(status_code=404, detail="Campaign not found")
    campaign, restaurant = row
    if campaign.status == "completed":
        return campaign_payload(campaign, restaurant.name)
    if failed_agent_only and not any(
        step.get("status") == "failed" and step.get("agent") in AGENT_DEFINITIONS
        for step in (campaign.workflow_progress or [])
    ):
        raise HTTPException(status_code=409, detail="There is no saved failed agent to retry.")

    now = datetime.now(timezone.utc)
    campaign.run_id = str(uuid4())
    if campaign.status == "needs_revision":
        campaign.agent_outputs = {key: value for key, value in (campaign.agent_outputs or {}).items() if key not in {"Quality Assurance", "Project Manager"}}
        campaign.qa_feedback = {}
        campaign.approval_status = "pending_human_review"
    stale_before = now - RUN_LEASE_TIMEOUT
    claim = db.execute(
        update(Campaign)
        .where(
            Campaign.id == campaign_id,
            Campaign.owner_user_id == user.id,
            or_(
                Campaign.status.in_(("failed", "needs_revision")),
                and_(
                    Campaign.status == "running",
                    or_(Campaign.run_started_at.is_(None), Campaign.run_started_at < stale_before),
                ),
            ),
        )
        .values(status="running", run_started_at=now)
        .execution_options(synchronize_session=False)
    )
    if claim.rowcount != 1:
        db.rollback()
        raise HTTPException(status_code=409, detail="This campaign is already running. Refresh its progress before retrying.")
    db.commit()
    db.refresh(campaign)
    return execute_and_save(campaign, restaurant, db, failed_agent_only=failed_agent_only)


@router.post("/{campaign_id}/retry/async", response_model=CampaignRead, status_code=status.HTTP_202_ACCEPTED)
def retry_campaign_async(campaign_id: int, background_tasks: BackgroundTasks, failed_agent_only: bool = False, db: Session = Depends(get_db), user: User = Depends(get_current_user)):
    row = db.execute(select(Campaign, Restaurant).join(Restaurant).where(Campaign.id == campaign_id, Campaign.owner_user_id == user.id, Restaurant.owner_user_id == user.id)).first()
    if not row:
        raise HTTPException(status_code=404, detail="Campaign not found")
    campaign, restaurant = row
    if campaign.status == "completed":
        return campaign_payload(campaign, restaurant.name)
    if failed_agent_only and not any(step.get("status") == "failed" and step.get("agent") in AGENT_DEFINITIONS for step in (campaign.workflow_progress or [])):
        raise HTTPException(status_code=409, detail="There is no saved failed agent to retry.")
    now = datetime.now(timezone.utc)
    campaign.run_id = str(uuid4())
    if campaign.status == "needs_revision":
        campaign.agent_outputs = {key: value for key, value in (campaign.agent_outputs or {}).items() if key not in {"Quality Assurance", "Project Manager"}}
        campaign.qa_feedback = {}
        campaign.approval_status = "pending_human_review"
    stale_before = now - RUN_LEASE_TIMEOUT
    claim = db.execute(
        update(Campaign).where(Campaign.id == campaign_id, Campaign.owner_user_id == user.id,
            or_(Campaign.status.in_(("failed", "needs_revision")), and_(Campaign.status == "running", or_(Campaign.run_started_at.is_(None), Campaign.run_started_at < stale_before))))
        .values(status="running", run_started_at=now).execution_options(synchronize_session=False)
    )
    if claim.rowcount != 1:
        db.rollback()
        raise HTTPException(status_code=409, detail="This campaign is already running. Refresh its progress before retrying.")
    db.commit()
    db.refresh(campaign)
    background_tasks.add_task(execute_campaign_job, campaign.id, db.get_bind(), failed_agent_only)
    return campaign_payload(campaign, restaurant.name)

@router.put("/{campaign_id}", response_model=CampaignRead)
def update_campaign(campaign_id: int, payload: CampaignCreate, db: Session = Depends(get_db), user: User = Depends(get_current_user)):
    campaign = db.scalar(select(Campaign).where(Campaign.id == campaign_id, Campaign.owner_user_id == user.id))
    if campaign is None: raise HTTPException(status_code=404, detail="Campaign not found")
    if campaign.status == "running": raise HTTPException(status_code=409, detail="A running campaign cannot be edited")
    restaurant = db.scalar(select(Restaurant).where(Restaurant.id == payload.restaurant_id, Restaurant.owner_user_id == user.id))
    if restaurant is None: raise HTTPException(status_code=404, detail="Restaurant not found")
    for key, value in payload.model_dump().items(): setattr(campaign, key, value)
    campaign.run_id = str(uuid4()); campaign.status = "draft"; campaign.approval_status = "pending_human_review"
    campaign.agent_outputs = {}; campaign.workflow_progress = []; campaign.qa_feedback = {}
    db.commit(); db.refresh(campaign)
    return campaign_payload(campaign, restaurant.name)

@router.delete("/{campaign_id}", status_code=204)
def delete_campaign(campaign_id: int, db: Session = Depends(get_db), user: User = Depends(get_current_user)):
    campaign = db.scalar(select(Campaign).where(Campaign.id == campaign_id, Campaign.owner_user_id == user.id))
    if campaign is None: raise HTTPException(status_code=404, detail="Campaign not found")
    if campaign.status == "running": raise HTTPException(status_code=409, detail="A running campaign cannot be deleted")
    db.delete(campaign); db.commit(); return Response(status_code=204)

@router.get("/{campaign_id}", response_model=CampaignRead)
def get_campaign(campaign_id: int, db: Session = Depends(get_db), user: User = Depends(get_current_user)):
    row = db.execute(select(Campaign, Restaurant.name).join(Restaurant).where(Campaign.id == campaign_id, Campaign.owner_user_id == user.id, Restaurant.owner_user_id == user.id)).first()
    if not row:
        raise HTTPException(status_code=404, detail="Campaign not found")
    return campaign_payload(*row)

@router.get("/runs/{run_id}", response_model=CampaignRead)
def get_campaign_run(run_id: UUID, db: Session = Depends(get_db), user: User = Depends(get_current_user)):
    row = db.execute(
        select(Campaign, Restaurant.name)
        .join(Restaurant)
        .where(Campaign.run_id == str(run_id), Campaign.owner_user_id == user.id, Restaurant.owner_user_id == user.id)
    ).first()
    if not row:
        raise HTTPException(status_code=404, detail="Campaign run not found")
    return campaign_payload(*row)


