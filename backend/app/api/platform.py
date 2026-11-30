"""Platform-wide administration APIs restricted to explicitly bootstrapped Super Admins."""
from fastapi import APIRouter, Depends, HTTPException, status
from sqlalchemy import delete, func, select
from sqlalchemy.orm import Session

from app.auth import get_current_user
from app.database import get_db
from app.models.restaurant import AgentExecution, Campaign, Restaurant
from app.models.user import User, UserSession
from app.models.workforce import EmployeeMembership, WorkforceActivity, WorkforceTask
from app.schemas.auth import PlatformRestaurantOwnerUpdate, PlatformUserStatusUpdate
from app.api.auth import user_payload

router = APIRouter(prefix="/platform", tags=["platform administration"])


def require_super_admin(user: User) -> User:
    if user.platform_role != "super_admin":
        raise HTTPException(status_code=status.HTTP_403_FORBIDDEN, detail="Super Admin permission is required.")
    return user


@router.get("/overview")
def platform_overview(db: Session = Depends(get_db), user: User = Depends(get_current_user)):
    require_super_admin(user)
    return {
        "users": db.scalar(select(func.count()).select_from(User)) or 0,
        "active_users": db.scalar(select(func.count()).select_from(User).where(User.is_active.is_(True))) or 0,
        "restaurants": db.scalar(select(func.count()).select_from(Restaurant)) or 0,
        "active_restaurants": db.scalar(select(func.count()).select_from(Restaurant).where(Restaurant.status == "active")) or 0,
        "campaigns": db.scalar(select(func.count()).select_from(Campaign)) or 0,
        "tasks": db.scalar(select(func.count()).select_from(WorkforceTask)) or 0,
        "agent_executions": db.scalar(select(func.count()).select_from(AgentExecution)) or 0,
    }


@router.get("/users")
def list_platform_users(db: Session = Depends(get_db), user: User = Depends(get_current_user)):
    require_super_admin(user)
    rows = db.scalars(select(User).order_by(User.created_at.desc(), User.id.desc()).limit(1000)).all()
    return [user_payload(db, row) for row in rows]


@router.patch("/users/{user_id}/status")
def update_platform_user_status(user_id: int, payload: PlatformUserStatusUpdate,
                                db: Session = Depends(get_db), user: User = Depends(get_current_user)):
    require_super_admin(user)
    target = db.get(User, user_id)
    if target is None:
        raise HTTPException(status_code=404, detail="User not found.")
    if target.id == user.id and not payload.is_active:
        raise HTTPException(status_code=409, detail="A Super Admin cannot deactivate their own account.")
    if target.platform_role == "super_admin" and not payload.is_active:
        active_admins = db.scalar(select(func.count()).select_from(User).where(
            User.platform_role == "super_admin", User.is_active.is_(True), User.email_verified.is_(True),
        )) or 0
        if active_admins <= 1:
            raise HTTPException(status_code=409, detail="The last active Super Admin cannot be deactivated.")
    target.is_active = payload.is_active
    if not payload.is_active:
        db.execute(delete(UserSession).where(UserSession.user_id == target.id))
    db.commit()
    db.refresh(target)
    return user_payload(db, target)


@router.get("/restaurants")
def list_platform_restaurants(db: Session = Depends(get_db), user: User = Depends(get_current_user)):
    require_super_admin(user)
    rows = db.execute(select(Restaurant, User.email).outerjoin(User, User.id == Restaurant.owner_user_id)
                      .order_by(Restaurant.id.desc()).limit(1000)).all()
    return [{"id": restaurant.id, "name": restaurant.name, "status": restaurant.status,
             "owner_user_id": restaurant.owner_user_id, "owner_email": owner_email}
            for restaurant, owner_email in rows]


@router.patch("/restaurants/{restaurant_id}/owner")
def transfer_restaurant_owner(restaurant_id: int, payload: PlatformRestaurantOwnerUpdate,
                              db: Session = Depends(get_db), user: User = Depends(get_current_user)):
    require_super_admin(user)
    restaurant = db.get(Restaurant, restaurant_id)
    if restaurant is None:
        raise HTTPException(status_code=404, detail="Restaurant not found.")
    owner = db.get(User, payload.owner_user_id)
    if owner is None or not owner.is_active or not owner.email_verified:
        raise HTTPException(status_code=422, detail="The new owner must have an active, verified account.")
    previous_owner_id = restaurant.owner_user_id
    if previous_owner_id == owner.id:
        return {"restaurant_id": restaurant.id, "owner_user_id": owner.id, "owner_email": owner.email}
    restaurant.owner_user_id = owner.id
    db.add(WorkforceActivity(
        restaurant_id=restaurant.id, actor_user_id=user.id,
        entity_type="restaurant", entity_id=restaurant.id, action="owner_transferred",
        details={"previous_owner_user_id": previous_owner_id, "new_owner_user_id": owner.id},
    ))
    db.commit()
    return {"restaurant_id": restaurant.id, "owner_user_id": owner.id, "owner_email": owner.email}


@router.get("/activity")
def list_platform_activity(limit: int = 100, db: Session = Depends(get_db), user: User = Depends(get_current_user)):
    require_super_admin(user)
    safe_limit = min(max(limit, 1), 250)
    rows = db.execute(select(WorkforceActivity, Restaurant.name)
                      .join(Restaurant, Restaurant.id == WorkforceActivity.restaurant_id)
                      .order_by(WorkforceActivity.created_at.desc(), WorkforceActivity.id.desc())
                      .limit(safe_limit)).all()
    return [{"id": item.id, "restaurant_id": item.restaurant_id, "restaurant_name": name,
             "entity_type": item.entity_type, "entity_id": item.entity_id, "action": item.action,
             "created_at": item.created_at, "details": item.details or {}}
            for item, name in rows]
