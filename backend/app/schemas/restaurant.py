from datetime import datetime
from pydantic import BaseModel, ConfigDict, Field

class RestaurantBase(BaseModel):
    name: str = Field(min_length=2, max_length=160)
    restaurant_type: str = Field(default="Restaurant", min_length=2, max_length=80)
    description: str = Field(default="", max_length=2000)
    location: str = Field(default="", max_length=180)
    address: str = Field(default="", max_length=400)
    phone: str = Field(default="", max_length=50)
    email: str = Field(default="", max_length=254)
    gallery_urls: list[str] = Field(default_factory=list, max_length=30)
    opening_hours: dict[str, str] = Field(default_factory=dict)
    status: str = Field(default="active", pattern="^(active|paused|closed)$")
    logo_url: str = Field(default="", max_length=500)
    cover_url: str = Field(default="", max_length=500)
    website: str = Field(default="", max_length=300)
    social_links: dict[str, str] = Field(default_factory=dict)
    preferred_language: str = Field(default="English", max_length=40)
    target_audience: str = Field(default="", max_length=300)
    brand_tone: str = Field(default="", max_length=160)
    marketing_goals: list[str] = Field(default_factory=list, max_length=12)

class RestaurantCreate(RestaurantBase):
    pass

class RestaurantUpdate(RestaurantBase):
    pass

class RestaurantRead(RestaurantBase):
    model_config = ConfigDict(from_attributes=True)
    id: int
    created_at: datetime
