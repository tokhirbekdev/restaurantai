from fastapi import APIRouter, Depends, HTTPException, Response, Request
from io import BytesIO
import os
from pydantic import BaseModel, Field
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.auth import get_current_user
from app.database import get_db
from app.models.restaurant import MenuCategory, MenuItem, Restaurant
from app.models.user import User

router = APIRouter(prefix="/restaurants/{restaurant_id}/menu", tags=["menus"])
public_router = APIRouter(prefix="/public/restaurants", tags=["public menu"])

class CategoryIn(BaseModel):
    name: str = Field(min_length=1, max_length=100)
    description: str = Field(default="", max_length=500)
    sort_order: int = 0

class ItemIn(BaseModel):
    category_id: int
    name: str = Field(min_length=1, max_length=160)
    description: str = Field(default="", max_length=1000)
    price: float = Field(ge=0)
    currency: str = Field(default="USD", pattern="^[A-Z]{3}$")
    photo_url: str = Field(default="", max_length=500)
    available: bool = True

def owned(db: Session, restaurant_id: int, user: User):
    row = db.scalar(select(Restaurant).where(Restaurant.id == restaurant_id, Restaurant.owner_user_id == user.id))
    if not row:
        raise HTTPException(404, "Restaurant not found")
    return row

def category_data(c):
    return {"id": c.id, "name": c.name, "description": c.description, "sort_order": c.sort_order}

def item_data(i):
    return {"id": i.id, "category_id": i.category_id, "name": i.name, "description": i.description, "price": i.price, "currency": i.currency, "photo_url": i.photo_url, "available": i.available}

def menu_data(db: Session, restaurant_id: int, public=False):
    cats = db.scalars(select(MenuCategory).where(MenuCategory.restaurant_id == restaurant_id).order_by(MenuCategory.sort_order, MenuCategory.id)).all()
    items = db.scalars(select(MenuItem).where(MenuItem.restaurant_id == restaurant_id, *([] if public else [])).order_by(MenuItem.name)).all()
    return {"categories": [category_data(c) for c in cats], "items": [item_data(i) for i in items if i.available or not public]}

@router.get("")
def get_menu(restaurant_id: int, db: Session = Depends(get_db), user: User = Depends(get_current_user)):
    owned(db, restaurant_id, user)
    return menu_data(db, restaurant_id)

@public_router.get("/{restaurant_id}/menu")
def public_menu(restaurant_id: int, db: Session = Depends(get_db)):
    row = db.get(Restaurant, restaurant_id)
    if not row or row.status != "active":
        raise HTTPException(404, "Menu not found")
    return {"restaurant": {"id": row.id, "name": row.name, "description": row.description, "logo_url": row.logo_url}, **menu_data(db, restaurant_id, public=True)}

@public_router.get("/{restaurant_id}/qr.png")
def public_menu_qr(restaurant_id: int, request: Request, db: Session = Depends(get_db)):
    row = db.get(Restaurant, restaurant_id)
    if not row or row.status != "active": raise HTTPException(404, "Menu not found")
    try:
        import qrcode
        frontend = os.getenv("FRONTEND_PUBLIC_URL", "http://localhost:3000").rstrip("/")
        image = qrcode.make(f"{frontend}/menu/{restaurant_id}")
        output = BytesIO(); image.save(output, format="PNG")
        return Response(output.getvalue(), media_type="image/png", headers={"Cache-Control": "public, max-age=300"})
    except ImportError as exc:
        raise HTTPException(503, "QR code support is unavailable. Install backend requirements.") from exc

@router.post("/categories", status_code=201)
def add_category(restaurant_id: int, payload: CategoryIn, db: Session = Depends(get_db), user: User = Depends(get_current_user)):
    owned(db, restaurant_id, user)
    row = MenuCategory(restaurant_id=restaurant_id, **payload.model_dump()); db.add(row); db.commit(); db.refresh(row)
    return category_data(row)

@router.put("/categories/{category_id}")
def update_category(restaurant_id: int, category_id: int, payload: CategoryIn, db: Session = Depends(get_db), user: User = Depends(get_current_user)):
    owned(db, restaurant_id, user); row = db.scalar(select(MenuCategory).where(MenuCategory.id == category_id, MenuCategory.restaurant_id == restaurant_id))
    if not row: raise HTTPException(404, "Menu category not found")
    for key, value in payload.model_dump().items(): setattr(row, key, value)
    db.commit(); db.refresh(row); return category_data(row)

@router.delete("/categories/{category_id}", status_code=204)
def delete_category(restaurant_id: int, category_id: int, db: Session = Depends(get_db), user: User = Depends(get_current_user)):
    owned(db, restaurant_id, user); row = db.scalar(select(MenuCategory).where(MenuCategory.id == category_id, MenuCategory.restaurant_id == restaurant_id))
    if not row: raise HTTPException(404, "Menu category not found")
    db.delete(row); db.commit(); return Response(status_code=204)

@router.post("/items", status_code=201)
def add_item(restaurant_id: int, payload: ItemIn, db: Session = Depends(get_db), user: User = Depends(get_current_user)):
    owned(db, restaurant_id, user)
    if not db.scalar(select(MenuCategory).where(MenuCategory.id == payload.category_id, MenuCategory.restaurant_id == restaurant_id)):
        raise HTTPException(422, "Category must belong to this restaurant")
    row = MenuItem(restaurant_id=restaurant_id, **payload.model_dump()); db.add(row); db.commit(); db.refresh(row); return item_data(row)

@router.put("/items/{item_id}")
def update_item(restaurant_id: int, item_id: int, payload: ItemIn, db: Session = Depends(get_db), user: User = Depends(get_current_user)):
    owned(db, restaurant_id, user); row = db.scalar(select(MenuItem).where(MenuItem.id == item_id, MenuItem.restaurant_id == restaurant_id))
    if not row: raise HTTPException(404, "Menu item not found")
    if not db.scalar(select(MenuCategory).where(MenuCategory.id == payload.category_id, MenuCategory.restaurant_id == restaurant_id)):
        raise HTTPException(422, "Category must belong to this restaurant")
    for key, value in payload.model_dump().items(): setattr(row, key, value)
    db.commit(); db.refresh(row); return item_data(row)

@router.delete("/items/{item_id}", status_code=204)
def delete_item(restaurant_id: int, item_id: int, db: Session = Depends(get_db), user: User = Depends(get_current_user)):
    owned(db, restaurant_id, user); row = db.scalar(select(MenuItem).where(MenuItem.id == item_id, MenuItem.restaurant_id == restaurant_id))
    if not row: raise HTTPException(404, "Menu item not found")
    db.delete(row); db.commit(); return Response(status_code=204)
