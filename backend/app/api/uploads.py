from pathlib import Path
from uuid import uuid4
from fastapi import APIRouter, Depends, File, HTTPException, UploadFile, Response
from sqlalchemy import select
from sqlalchemy.orm import Session
from app.auth import get_current_user
from app.database import get_db
from app.models.restaurant import MenuItem, Restaurant
from app.models.user import User

router = APIRouter(prefix="/restaurants/{restaurant_id}/images", tags=["images"])
UPLOAD_DIR = Path(__file__).resolve().parents[2] / "uploads"
MAX_BYTES = 8 * 1024 * 1024
ALLOWED = {"image/jpeg": ".jpg", "image/png": ".png", "image/webp": ".webp", "image/gif": ".gif"}

@router.post("")
async def upload_image(restaurant_id: int, kind: str, file: UploadFile = File(...), db: Session = Depends(get_db), user: User = Depends(get_current_user)):
    restaurant = db.scalar(select(Restaurant).where(Restaurant.id == restaurant_id, Restaurant.owner_user_id == user.id))
    if not restaurant: raise HTTPException(404, "Restaurant not found")
    if kind not in {"logo", "cover", "food", "gallery"}: raise HTTPException(422, "Image kind must be logo, cover, food, or gallery")
    extension = ALLOWED.get(file.content_type or "")
    if not extension: raise HTTPException(415, "Upload a JPEG, PNG, WebP, or GIF image")
    data = await file.read(MAX_BYTES + 1)
    if not data: raise HTTPException(422, "Image file is empty")
    if len(data) > MAX_BYTES: raise HTTPException(413, "Image must be 8 MB or smaller")
    signatures = {"image/jpeg": data.startswith(b"\xff\xd8\xff"), "image/png": data.startswith(b"\x89PNG\r\n\x1a\n"),
                  "image/gif": data.startswith((b"GIF87a", b"GIF89a")),
                  "image/webp": len(data) >= 12 and data.startswith(b"RIFF") and data[8:12] == b"WEBP"}
    if not signatures.get(file.content_type, False):
        raise HTTPException(415, "Image contents do not match the declared image type")
    UPLOAD_DIR.mkdir(parents=True, exist_ok=True)
    name = f"{restaurant_id}-{kind}-{uuid4().hex}{extension}"
    (UPLOAD_DIR / name).write_bytes(data)
    if kind == "gallery":
        restaurant.gallery_urls = [*(restaurant.gallery_urls or []), f"/uploads/{name}"]
        db.commit()
    return {"url": f"/uploads/{name}", "kind": kind, "size": len(data)}

@router.delete("/{filename}", status_code=204)
def delete_image(restaurant_id: int, filename: str, db: Session = Depends(get_db), user: User = Depends(get_current_user)):
    restaurant = db.scalar(select(Restaurant).where(Restaurant.id == restaurant_id, Restaurant.owner_user_id == user.id))
    if not restaurant: raise HTTPException(404, "Restaurant not found")
    if Path(filename).name != filename or not filename.startswith(f"{restaurant_id}-"):
        raise HTTPException(404, "Image not found")
    path = UPLOAD_DIR / filename
    if not path.is_file(): raise HTTPException(404, "Image not found")
    url = f"/uploads/{filename}"
    if restaurant.logo_url.endswith(url): restaurant.logo_url = ""
    if restaurant.cover_url.endswith(url): restaurant.cover_url = ""
    restaurant.gallery_urls = [item for item in (restaurant.gallery_urls or []) if not item.endswith(url)]
    for item in db.scalars(select(MenuItem).where(MenuItem.restaurant_id == restaurant_id)).all():
        if item.photo_url.endswith(url): item.photo_url = ""
    db.commit()
    path.unlink()
    return Response(status_code=204)
