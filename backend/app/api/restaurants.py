from fastapi import APIRouter, Depends, HTTPException, Response, status
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.database import get_db
from app.auth import get_current_user
from app.models.restaurant import MenuCategory, MenuItem, Restaurant
from app.models.user import User
from app.models.workforce import EmployeeMembership
from app.schemas.restaurant import RestaurantCreate, RestaurantRead, RestaurantUpdate
from app.api.workforce import restaurant_scope

router = APIRouter(prefix="/restaurants", tags=["restaurants"])

def owned_restaurant(db: Session, restaurant_id: int, user: User, permission: str = "restaurants.manage") -> Restaurant:
    restaurant, _ = restaurant_scope(db, restaurant_id, user, permission)
    return restaurant

@router.get("", response_model=list[RestaurantRead])
def list_restaurants(db: Session = Depends(get_db), user: User = Depends(get_current_user)):
    if user.platform_role == "super_admin":
        return db.scalars(select(Restaurant).order_by(Restaurant.id.desc())).all()
    owned = db.scalars(select(Restaurant).where(Restaurant.owner_user_id == user.id)).all()
    assigned = db.scalars(select(Restaurant).join(EmployeeMembership, EmployeeMembership.restaurant_id == Restaurant.id).where(
        EmployeeMembership.user_id == user.id, EmployeeMembership.status == "active")).all()
    combined = {restaurant.id: restaurant for restaurant in [*owned, *assigned]}
    return sorted(combined.values(), key=lambda restaurant: restaurant.id, reverse=True)

@router.post("/sample-data", response_model=list[RestaurantRead], status_code=status.HTTP_201_CREATED)
def add_sample_data(db: Session = Depends(get_db), user: User = Depends(get_current_user)):
    """Add clearly labeled, editable demo restaurants and menus to the signed-in workspace."""
    if user.platform_role != "super_admin" and db.scalar(select(EmployeeMembership.id).where(EmployeeMembership.user_id == user.id).limit(1)) is not None:
        raise HTTPException(status_code=403, detail="Sample restaurants are available to restaurant owners only.")
    samples = [
        {"name": "Juniper & Rye (Sample)", "restaurant_type": "Neighborhood bistro", "description": "SAMPLE DATA — A neighborhood bistro serving seasonal plates, fresh pasta, and local wines.", "location": "Portland, Oregon", "address": "128 Alder Street, Portland, OR", "phone": "+1 503 555 0148", "website": "", "social_links": {}, "preferred_language": "English", "target_audience": "Nearby residents, couples, and weekend diners", "brand_tone": "Warm, seasonal, welcoming", "marketing_goals": ["Grow local awareness", "Increase weekday visits"], "menu": [("Small plates", [("Roasted carrots", "Whipped labneh, herbs", 12), ("Mushroom toast", "Sourdough, thyme", 14)]), ("Mains", [("Market pasta", "Seasonal vegetables and parmesan", 24), ("Cider braised chicken", "Root vegetables, pan jus", 28)])]},
        {"name": "Bluebird Coffee House (Sample)", "restaurant_type": "Cafe", "description": "SAMPLE DATA — An independent cafe with espresso, house pastries, and a relaxed all-day menu.", "location": "Madison, Wisconsin", "address": "42 State Street, Madison, WI", "phone": "+1 608 555 0127", "website": "", "social_links": {}, "preferred_language": "English", "target_audience": "Students, remote workers, and downtown neighbors", "brand_tone": "Bright, friendly, unhurried", "marketing_goals": ["Build social following", "Grow repeat visits"], "menu": [("Coffee", [("Honey oat latte", "Double espresso, oat milk, local honey", 6), ("Cold brew", "Slow-steeped house blend", 5)]), ("Bakery", [("Blueberry scone", "Baked each morning", 4), ("Almond croissant", "Butter pastry, toasted almonds", 5)])]},
    ]
    created = []
    for sample in samples:
        existing = db.scalar(select(Restaurant).where(Restaurant.owner_user_id == user.id, Restaurant.name == sample["name"]))
        if existing:
            created.append(existing); continue
        menu = sample.pop("menu")
        restaurant = Restaurant(**sample, owner_user_id=user.id)
        db.add(restaurant); db.flush()
        for index, (category_name, entries) in enumerate(menu):
            category = MenuCategory(restaurant_id=restaurant.id, name=category_name, sort_order=index)
            db.add(category); db.flush()
            for item_name, description, price in entries:
                db.add(MenuItem(restaurant_id=restaurant.id, category_id=category.id, name=item_name, description=description, price=price, currency="USD"))
        created.append(restaurant)
    db.commit()
    for row in created: db.refresh(row)
    return created

@router.post("", response_model=RestaurantRead, status_code=status.HTTP_201_CREATED)
def create_restaurant(payload: RestaurantCreate, db: Session = Depends(get_db), user: User = Depends(get_current_user)):
    if user.platform_role != "super_admin" and db.scalar(select(EmployeeMembership.id).where(
            EmployeeMembership.user_id == user.id, EmployeeMembership.status == "active").limit(1)) is not None \
            and db.scalar(select(Restaurant.id).where(Restaurant.owner_user_id == user.id).limit(1)) is None:
        raise HTTPException(status_code=403, detail="A team member cannot create a restaurant workspace.")
    restaurant = Restaurant(**payload.model_dump(), owner_user_id=user.id)
    db.add(restaurant)
    db.commit()
    db.refresh(restaurant)
    return restaurant

@router.get("/{restaurant_id}", response_model=RestaurantRead)
def get_restaurant(restaurant_id: int, db: Session = Depends(get_db), user: User = Depends(get_current_user)):
    return owned_restaurant(db, restaurant_id, user, "restaurants.view")

@router.put("/{restaurant_id}", response_model=RestaurantRead)
def update_restaurant(restaurant_id: int, payload: RestaurantUpdate, db: Session = Depends(get_db), user: User = Depends(get_current_user)):
    restaurant = owned_restaurant(db, restaurant_id, user, "restaurants.manage")
    for key, value in payload.model_dump().items():
        setattr(restaurant, key, value)
    db.commit()
    db.refresh(restaurant)
    return restaurant

@router.delete("/{restaurant_id}", status_code=status.HTTP_204_NO_CONTENT)
def delete_restaurant(restaurant_id: int, db: Session = Depends(get_db), user: User = Depends(get_current_user)):
    restaurant = owned_restaurant(db, restaurant_id, user, "restaurants.manage")
    db.delete(restaurant)
    db.commit()
    return Response(status_code=status.HTTP_204_NO_CONTENT)
