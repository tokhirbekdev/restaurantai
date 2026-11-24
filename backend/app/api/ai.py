from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel, Field
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.agents.service import ai_http_error, get_ai_service
from app.auth import get_current_user
from app.database import get_db
from app.models.restaurant import MenuCategory, MenuItem, Restaurant
from app.models.user import User

router = APIRouter(tags=["restaurant AI"])


class AssistantMessage(BaseModel):
    role: str = Field(pattern="^(user|assistant)$")
    content: str = Field(min_length=1, max_length=4000)


class AssistantRequest(BaseModel):
    restaurant_id: int
    message: str = Field(min_length=1, max_length=4000)
    history: list[AssistantMessage] = Field(default_factory=list, max_length=12)


class MenuDescriptionRequest(BaseModel):
    name: str = Field(min_length=1, max_length=160)
    category: str = Field(default="", max_length=100)
    ingredients: str = Field(default="", max_length=1000)
    language: str = Field(default="", max_length=60)


def owned_restaurant(db: Session, restaurant_id: int, user: User) -> Restaurant:
    restaurant = db.scalar(select(Restaurant).where(
        Restaurant.id == restaurant_id, Restaurant.owner_user_id == user.id,
    ))
    if restaurant is None:
        raise HTTPException(404, "Restaurant not found")
    return restaurant


@router.post("/ai/assistant")
def restaurant_assistant(payload: AssistantRequest, db: Session = Depends(get_db), user: User = Depends(get_current_user)):
    restaurant = owned_restaurant(db, payload.restaurant_id, user)
    categories = db.scalars(select(MenuCategory).where(MenuCategory.restaurant_id == restaurant.id).order_by(MenuCategory.sort_order)).all()
    items = db.scalars(select(MenuItem).where(
        MenuItem.restaurant_id == restaurant.id, MenuItem.available.is_(True),
    ).order_by(MenuItem.name)).all()
    context = {
        "restaurant": {
            "name": restaurant.name, "type": restaurant.restaurant_type,
            "description": restaurant.description, "location": restaurant.location,
            "address": restaurant.address, "opening_hours": restaurant.opening_hours,
            "brand_tone": restaurant.brand_tone, "language": restaurant.preferred_language,
            "menu": [{"category": next((c.name for c in categories if c.id == item.category_id), ""),
                      "name": item.name, "description": item.description, "price": item.price,
                      "currency": item.currency} for item in items],
        },
        "history": [message.model_dump() for message in payload.history[-12:]],
        "message": payload.message,
    }
    instructions = (
        "You are the restaurant's practical AI assistant. Answer the user's question using only the supplied "
        "restaurant profile and menu. Do not invent menu items, prices, hours, policies, or business facts. "
        "If information is missing, say so plainly. Be concise and helpful. Return JSON with one string field: answer."
    )
    try:
        service = get_ai_service()
        result = service.generate_json("Restaurant Assistant", instructions, context)
        answer = result.get("answer")
        if not isinstance(answer, str) or not answer.strip():
            raise ValueError("The AI provider returned no assistant answer.")
        return {"answer": answer.strip(), "provider": service.name, "mode": service.mode}
    except Exception as exc:
        raise ai_http_error(exc, "Restaurant Assistant") from None


@router.post("/restaurants/{restaurant_id}/menu/generate-description")
def generate_menu_description(restaurant_id: int, payload: MenuDescriptionRequest,
                              db: Session = Depends(get_db), user: User = Depends(get_current_user)):
    restaurant = owned_restaurant(db, restaurant_id, user)
    context = {
        "restaurant": {"name": restaurant.name, "type": restaurant.restaurant_type,
                       "brand_tone": restaurant.brand_tone, "language": payload.language or restaurant.preferred_language},
        "menu_item": {"name": payload.name, "category": payload.category, "known_ingredients": payload.ingredients},
    }
    instructions = (
        "Write a clear, appealing menu description for this restaurant item. Use only the item name and known "
        "ingredients supplied; do not invent ingredients, dietary claims, provenance, or preparation methods. "
        "Keep it to one concise sentence in the requested language. Return JSON with one string field: description."
    )
    try:
        service = get_ai_service()
        result = service.generate_json("Menu AI", instructions, context)
        description = result.get("description")
        if not isinstance(description, str) or not description.strip():
            raise ValueError("The AI provider returned no menu description.")
        return {"description": description.strip(), "provider": service.name, "mode": service.mode}
    except Exception as exc:
        raise ai_http_error(exc, "Menu AI") from None
