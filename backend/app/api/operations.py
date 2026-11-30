from datetime import datetime, timezone
from fastapi import APIRouter, Depends, HTTPException, Response
from pydantic import BaseModel, Field
from sqlalchemy import select, func
from sqlalchemy.orm import Session
from app.auth import get_current_user
from app.database import get_db
from app.models.restaurant import AgentExecution, Campaign, Reservation, Restaurant, Review, SocialPost
from app.models.user import User
from app.agents.providers import get_provider
from app.api.workforce import accessible_restaurant_ids, restaurant_scope

router = APIRouter(tags=["reviews, reservations, analytics"])

def restaurant_owned(db, rid, user, permission="operations.view"):
    row, _ = restaurant_scope(db, rid, user, permission)
    return row

class ReviewIn(BaseModel):
    restaurant_id: int
    customer_name: str = Field(min_length=1, max_length=160)
    rating: int = Field(ge=1, le=5)
    comment: str = Field(default="", max_length=5000)
    source: str = Field(default="manual", max_length=40)

class ReviewResponse(BaseModel):
    response: str = Field(min_length=1, max_length=5000)

class ReservationIn(BaseModel):
    restaurant_id: int
    customer_name: str = Field(min_length=1, max_length=160)
    contact: str = Field(min_length=3, max_length=254)
    starts_at: datetime
    guests: int = Field(ge=1, le=100)
    status: str = Field(default="confirmed", pattern="^(confirmed|seated|cancelled|completed|no_show)$")
    notes: str = Field(default="", max_length=1000)

class ReservationStatus(BaseModel):
    status: str = Field(pattern="^(confirmed|seated|cancelled|completed|no_show)$")

def review_data(row):
    return {"id": row.id, "restaurant_id": row.restaurant_id, "customer_name": row.customer_name, "rating": row.rating,
            "comment": row.comment, "source": row.source, "response": row.response, "responded_at": row.responded_at.isoformat() if row.responded_at else None,
            "created_at": row.created_at.isoformat()}

def reservation_data(row):
    return {"id": row.id, "restaurant_id": row.restaurant_id, "customer_name": row.customer_name, "contact": row.contact,
            "starts_at": row.starts_at.isoformat(), "guests": row.guests, "status": row.status, "notes": row.notes, "created_at": row.created_at.isoformat()}

@router.get("/reviews")
def list_reviews(restaurant_id: int | None = None, db: Session = Depends(get_db), user: User = Depends(get_current_user)):
    ids = [restaurant_id] if restaurant_id is not None else accessible_restaurant_ids(db, user, "operations.view")
    if restaurant_id is not None: restaurant_owned(db, restaurant_id, user, "operations.view")
    q = select(Review).where(Review.restaurant_id.in_(ids))
    return [review_data(r) for r in db.scalars(q.order_by(Review.created_at.desc())).all()]

@router.post("/reviews", status_code=201)
def create_review(payload: ReviewIn, db: Session = Depends(get_db), user: User = Depends(get_current_user)):
    restaurant_owned(db, payload.restaurant_id, user, "operations.manage")
    row = Review(**payload.model_dump(), owner_user_id=user.id); db.add(row); db.commit(); db.refresh(row); return review_data(row)

@router.put("/reviews/{review_id}/response")
def respond_review(review_id: int, payload: ReviewResponse, db: Session = Depends(get_db), user: User = Depends(get_current_user)):
    row = db.get(Review, review_id)
    if row is None: raise HTTPException(404, "Review not found")
    restaurant_owned(db, row.restaurant_id, user, "operations.manage")
    row.response = payload.response; row.responded_at = datetime.now(timezone.utc); db.commit(); db.refresh(row); return review_data(row)

@router.post("/reviews/{review_id}/suggest-response")
def suggest_review_response(review_id: int, db: Session = Depends(get_db), user: User = Depends(get_current_user)):
    row = db.get(Review, review_id)
    if row is None: raise HTTPException(404, "Review not found")
    restaurant_owned(db, row.restaurant_id, user, "ai.execute")
    restaurant = restaurant_owned(db, row.restaurant_id, user)
    try:
        provider = get_provider()
        result = provider.generate("Review Response", "Draft a concise, empathetic restaurant review reply. Do not claim a remedy or fact not given. Return JSON with response string.",
            {"restaurant": {"name": restaurant.name, "brand_tone": restaurant.brand_tone}, "review": {"rating": row.rating, "comment": row.comment, "customer_name": row.customer_name}})
        suggestion = result.get("response")
        if not isinstance(suggestion, str) or not suggestion: raise ValueError("No response suggestion was returned")
        return {"suggestion": suggestion, "provider": provider.name, "mode": provider.mode, "saved": False}
    except Exception as exc: raise HTTPException(503, "Review response suggestion is unavailable. Check AI provider configuration.") from exc

@router.delete("/reviews/{review_id}", status_code=204)
def delete_review(review_id: int, db: Session = Depends(get_db), user: User = Depends(get_current_user)):
    row = db.get(Review, review_id)
    if row is None: raise HTTPException(404, "Review not found")
    restaurant_owned(db, row.restaurant_id, user, "operations.manage")
    db.delete(row); db.commit(); return Response(status_code=204)

@router.get("/reservations")
def list_reservations(restaurant_id: int | None = None, status: str | None = None, db: Session = Depends(get_db), user: User = Depends(get_current_user)):
    ids = [restaurant_id] if restaurant_id is not None else accessible_restaurant_ids(db, user, "operations.view")
    if restaurant_id is not None: restaurant_owned(db, restaurant_id, user, "operations.view")
    q = select(Reservation).where(Reservation.restaurant_id.in_(ids))
    if status: q = q.where(Reservation.status == status)
    return [reservation_data(r) for r in db.scalars(q.order_by(Reservation.starts_at)).all()]

@router.post("/reservations", status_code=201)
def create_reservation(payload: ReservationIn, db: Session = Depends(get_db), user: User = Depends(get_current_user)):
    restaurant_owned(db, payload.restaurant_id, user, "operations.manage")
    starts = payload.starts_at
    if starts.tzinfo is None: starts = starts.replace(tzinfo=timezone.utc)
    row = Reservation(**{**payload.model_dump(), "starts_at": starts}, owner_user_id=user.id); db.add(row); db.commit(); db.refresh(row); return reservation_data(row)

@router.put("/reservations/{reservation_id}")
def update_reservation(reservation_id: int, payload: ReservationIn, db: Session = Depends(get_db), user: User = Depends(get_current_user)):
    row = db.get(Reservation, reservation_id)
    if row is None: raise HTTPException(404, "Reservation not found")
    restaurant_owned(db, row.restaurant_id, user, "operations.manage")
    if payload.restaurant_id != row.restaurant_id: raise HTTPException(404, "Reservation not found")
    for key, value in payload.model_dump().items(): setattr(row, key, value)
    if row.starts_at.tzinfo is None: row.starts_at = row.starts_at.replace(tzinfo=timezone.utc)
    db.commit(); db.refresh(row); return reservation_data(row)

@router.put("/reservations/{reservation_id}/status")
def update_reservation_status(reservation_id: int, payload: ReservationStatus, db: Session = Depends(get_db), user: User = Depends(get_current_user)):
    row = db.get(Reservation, reservation_id)
    if row is None: raise HTTPException(404, "Reservation not found")
    restaurant_owned(db, row.restaurant_id, user, "operations.manage")
    row.status = payload.status; db.commit(); db.refresh(row); return reservation_data(row)

@router.delete("/reservations/{reservation_id}", status_code=204)
def delete_reservation(reservation_id: int, db: Session = Depends(get_db), user: User = Depends(get_current_user)):
    row = db.get(Reservation, reservation_id)
    if row is None: raise HTTPException(404, "Reservation not found")
    restaurant_owned(db, row.restaurant_id, user, "operations.manage")
    db.delete(row); db.commit(); return Response(status_code=204)

@router.get("/analytics/summary")
def analytics_summary(restaurant_id: int | None = None, db: Session = Depends(get_db), user: User = Depends(get_current_user)):
    restaurant_ids = [restaurant_id] if restaurant_id is not None else accessible_restaurant_ids(db, user, "reports.view")
    if restaurant_id is not None: restaurant_owned(db, restaurant_id, user, "reports.view")
    def count(model, *criteria): return db.scalar(select(func.count()).select_from(model).where(*criteria)) or 0
    campaign_filter = [Campaign.restaurant_id.in_(restaurant_ids)]
    execution_filter = [AgentExecution.restaurant_id.in_(restaurant_ids)]
    review_filter = [Review.restaurant_id.in_(restaurant_ids)]
    social_filter = [SocialPost.restaurant_id.in_(restaurant_ids)]
    campaigns = count(Campaign, *campaign_filter)
    approved = count(Campaign, *campaign_filter, Campaign.approval_status == "approved")
    rejected = count(Campaign, *campaign_filter, Campaign.approval_status == "rejected")
    return {"restaurants": 1 if restaurant_id else count(Restaurant, Restaurant.id.in_(restaurant_ids)), "campaigns": campaigns,
            "active_campaigns": count(Campaign, *campaign_filter, Campaign.status == "running"),
            "agent_executions": count(AgentExecution, *execution_filter), "agent_failures": count(AgentExecution, *execution_filter, AgentExecution.status == "failed"),
            "approved_campaigns": approved, "rejected_campaigns": rejected, "approval_rate": round(approved/(approved+rejected)*100, 1) if approved+rejected else None,
            "social_drafts": count(SocialPost, *social_filter), "published_posts": count(SocialPost, *social_filter, SocialPost.status == "published"),
            "reviews": count(Review, *review_filter), "average_rating": round(db.scalar(select(func.avg(Review.rating)).where(*review_filter)), 2) if count(Review, *review_filter) else None,
            "external_reach": None, "external_engagement": None, "note": "Reach and engagement are unavailable until Meta analytics is connected."}
