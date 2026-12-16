from datetime import datetime, timedelta, timezone

from fastapi import APIRouter, Depends
from sqlalchemy import func, select
from sqlalchemy.orm import Session, load_only

from app.database import get_db
from app.auth import get_current_user
from app.models.restaurant import Campaign, MenuItem, Restaurant, SocialConnection, SocialPost
from app.models.user import User
from app.agents.providers import provider_configuration
from app.api.social import connection_status
from app.api.workforce import accessible_restaurant_ids

router = APIRouter(prefix="/dashboard", tags=["dashboard"])


@router.get("/ai-provider")
def ai_provider_status(user: User = Depends(get_current_user)):
    return provider_configuration()


@router.get("/summary")
def dashboard_summary(db: Session = Depends(get_db), user: User = Depends(get_current_user)):
    restaurant_ids = accessible_restaurant_ids(db, user, "reports.view")
    # Workspace summaries need connection status only. Keep this core route
    # independent of newer optional SocialConnection columns so an Instagram
    # schema mismatch cannot prevent restaurants and campaigns from loading.
    social_connection = db.scalar(
        select(SocialConnection)
        .options(load_only(
            SocialConnection.user_token,
            SocialConnection.user_token_expires_at,
            SocialConnection.page_id,
            SocialConnection.page_name,
            SocialConnection.page_token,
            SocialConnection.page_token_expires_at,
            SocialConnection.instagram_id,
            SocialConnection.instagram_username,
            SocialConnection.instagram_token,
            SocialConnection.instagram_token_expires_at,
        ))
        .where(SocialConnection.owner_user_id == user.id)
    )
    social_status = connection_status(social_connection)
    now = datetime.now(timezone.utc)
    activity_start = now.date() - timedelta(days=29)
    month_start = now.replace(day=1, hour=0, minute=0, second=0, microsecond=0)
    previous_month_start = (month_start - timedelta(days=1)).replace(day=1)
    this_month = db.scalar(select(func.count()).select_from(Campaign).where(Campaign.restaurant_id.in_(restaurant_ids), Campaign.created_at >= month_start)) or 0
    previous_month = db.scalar(select(func.count()).select_from(Campaign).where(Campaign.restaurant_id.in_(restaurant_ids), Campaign.created_at >= previous_month_start, Campaign.created_at < month_start)) or 0
    completed_decisions = db.scalar(select(func.count()).select_from(Campaign).where(Campaign.restaurant_id.in_(restaurant_ids), Campaign.approval_status.in_(("approved", "rejected")))) or 0
    approved_decisions = db.scalar(select(func.count()).select_from(Campaign).where(Campaign.restaurant_id.in_(restaurant_ids), Campaign.approval_status == "approved")) or 0
    activity_rows = db.execute(
        select(Campaign, Restaurant.name).join(Restaurant, Campaign.restaurant_id == Restaurant.id)
        .where(Campaign.restaurant_id.in_(restaurant_ids))
        .order_by(Campaign.created_at.desc()).limit(6)
    ).all()
    activity_counts: dict[str, int] = {}
    activity_datetimes = db.scalars(
        select(Campaign.created_at).where(
            Campaign.restaurant_id.in_(restaurant_ids),
            Campaign.created_at >= datetime.combine(activity_start, datetime.min.time(), tzinfo=timezone.utc),
        )
    ).all()
    for created_at in activity_datetimes:
        day = created_at.date().isoformat()
        activity_counts[day] = activity_counts.get(day, 0) + 1
    campaign_activity = [
        {"date": (activity_start + timedelta(days=offset)).isoformat(),
         "campaigns": activity_counts.get((activity_start + timedelta(days=offset)).isoformat(), 0)}
        for offset in range(30)
    ]
    return {
        "total_restaurants": len(restaurant_ids),
        "total_menu_items": db.scalar(select(func.count()).select_from(MenuItem).where(MenuItem.restaurant_id.in_(restaurant_ids))) or 0,
        "total_social_drafts": db.scalar(select(func.count()).select_from(SocialPost).where(SocialPost.restaurant_id.in_(restaurant_ids))) or 0,
        "social_connection_status": {platform: info["status"] for platform, info in social_status.items() if platform in {"instagram", "facebook"}},
        "total_campaigns": db.scalar(select(func.count()).select_from(Campaign).where(Campaign.restaurant_id.in_(restaurant_ids))) or 0,
        "active_campaigns": db.scalar(
            select(func.count()).select_from(Campaign).where(Campaign.restaurant_id.in_(restaurant_ids), Campaign.status == "running")
        ) or 0,
        "awaiting_approval": db.scalar(select(func.count()).select_from(Campaign).where(Campaign.restaurant_id.in_(restaurant_ids), Campaign.status.in_(("completed", "needs_revision")), Campaign.approval_status == "pending_human_review")) or 0,
        "approval_rate": round(approved_decisions / completed_decisions * 100, 1) if completed_decisions else None,
        "campaigns_this_month": this_month,
        "campaign_growth": round((this_month - previous_month) / previous_month * 100, 1) if previous_month else None,
        "campaign_activity": campaign_activity,
        "activity": [{"id": campaign.id, "kind": "campaign", "title": campaign.name, "restaurant": restaurant_name,
                      "time": campaign.created_at.isoformat(), "status": campaign.status} for campaign, restaurant_name in activity_rows],
    }
