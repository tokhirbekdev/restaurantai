from datetime import datetime

from pydantic import BaseModel, Field


class Credentials(BaseModel):
    email: str = Field(min_length=3, max_length=254)
    password: str = Field(min_length=12, max_length=1024)
    full_name: str = Field(default="", max_length=160)


class PasswordChange(BaseModel):
    current_password: str = Field(min_length=1, max_length=1024)
    new_password: str = Field(min_length=12, max_length=1024)


class PasswordResetRequest(BaseModel):
    email: str = Field(min_length=3, max_length=254, pattern=r"^[^@\s]+@[^@\s]+\.[^@\s]+$")


class PasswordResetComplete(BaseModel):
    token: str = Field(min_length=32, max_length=200)
    new_password: str = Field(min_length=12, max_length=1024)


class EmailVerificationRequest(BaseModel):
    email: str = Field(min_length=3, max_length=254, pattern=r"^[^@\s]+@[^@\s]+\.[^@\s]+$")


class EmailVerificationComplete(BaseModel):
    token: str = Field(min_length=32, max_length=200)


class UserProfileUpdate(BaseModel):
    full_name: str = Field(min_length=2, max_length=160)


class SuperAdminBootstrap(BaseModel):
    bootstrap_token: str = Field(min_length=32, max_length=512)


class PlatformUserStatusUpdate(BaseModel):
    is_active: bool


class PlatformRestaurantOwnerUpdate(BaseModel):
    owner_user_id: int = Field(ge=1)


class UserRead(BaseModel):
    id: int
    email: str
    created_at: datetime
    full_name: str = ""
    role: str = "restaurant_owner"
    roles: list[str] = Field(default_factory=list)
    is_active: bool = True
    email_verified: bool = True


class AuthResponse(UserRead):
    access_token: str
    token_type: str = "bearer"
