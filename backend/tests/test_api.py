import hashlib
import base64
import json
import logging
import os
from datetime import datetime, timedelta, timezone
import pytest
import httpx
from fastapi import HTTPException
from fastapi.testclient import TestClient
from sqlalchemy import create_engine, event, select
from sqlalchemy.orm import sessionmaker
from sqlalchemy.pool import StaticPool

from app.database import get_db
# CORS middleware snapshots this value when the app is imported. Keep test
# startup aligned with the exact local frontend origins used by the suite.
os.environ["APP_ENV"] = "test"
os.environ["FRONTEND_ORIGIN"] = "http://localhost:3000,http://127.0.0.1:3000"
from app.main import app
from app.models.restaurant import Base, Campaign, GeneratedImage, MetaOAuthState, Restaurant, SocialConnection, SocialPost
from app.api import social as social_api
from app.api import ai as ai_api
from app.api import uploads as uploads_api
from app.models.user import User, UserSession
from app.auth import SESSION_COOKIE, cookie_settings, hash_password, needs_password_rehash
from app.security import allowed_origins, auth_rate_limiter
from app.agents.definitions import AGENT_DEFINITIONS, SPECIALIST_ORDER
from app.agents.providers import GeminiProvider, GeminiProviderError, MockProvider, OpenAIProvider, OpenAIProviderError, get_provider
from app.agents.workflow import run_campaign
from app.agents.workflow import CampaignRunError

engine = create_engine("sqlite://", connect_args={"check_same_thread": False}, poolclass=StaticPool)
@event.listens_for(engine, "connect")
def enable_test_sqlite_foreign_keys(dbapi_connection, _connection_record):
    dbapi_connection.execute("PRAGMA foreign_keys=ON")

TestingSession = sessionmaker(bind=engine, autoflush=False, autocommit=False)
Base.metadata.create_all(engine)

def override_db():
    db = TestingSession()
    try:
        yield db
    finally:
        db.close()

app.dependency_overrides[get_db] = override_db
client = TestClient(app, headers={"Origin": "http://localhost:3000"})

def valid_png_bytes():
    from io import BytesIO
    from PIL import Image

    buffer = BytesIO()
    Image.new("RGB", (1, 1), (120, 80, 40)).save(buffer, format="PNG")
    return buffer.getvalue()

@pytest.fixture(autouse=True)
def clean_db(monkeypatch, request):
    # The developer's backend/.env may select OpenAI. Every test defaults to local mock mode;
    # individual provider tests opt in to mocked OpenAI behavior explicitly.
    monkeypatch.setenv("AI_PROVIDER", "mock")
    monkeypatch.delenv("OPENAI_API_KEY", raising=False)
    monkeypatch.delenv("APP_ENV", raising=False)
    monkeypatch.delenv("AUTH_COOKIE_SECURE", raising=False)
    monkeypatch.setenv("AUTH_COOKIE_SAMESITE", "lax")
    monkeypatch.setenv("FRONTEND_ORIGIN", "http://localhost:3000,http://127.0.0.1:3000")
    auth_rate_limiter.clear()
    client.cookies.clear()
    Base.metadata.drop_all(engine)
    Base.metadata.create_all(engine)
    if not request.node.name.startswith("test_auth_"):
        response = client.post("/api/v1/auth/register", json={"email": "suite@example.com", "password": "suite-test-password-123"})
        assert response.status_code == 201
    yield

def test_health_and_restaurant_crud():
    assert client.get("/health").json()["status"] == "ok"
    assert client.get("/api/v1").status_code == 404
    payload = {"name": "Milda Kitchen", "restaurant_type": "Modern Latvian", "location": "Riga, Latvia", "preferred_language": "Latvian", "social_links": {"instagram": "https://instagram.com/milda"}, "marketing_goals": ["Grow local awareness"]}
    created = client.post("/api/v1/restaurants", json=payload)
    assert created.status_code == 201
    restaurant_id = created.json()["id"]
    assert client.get(f"/api/v1/restaurants/{restaurant_id}").json()["name"] == "Milda Kitchen"
    updated = {**payload, "name": "Milda Bistro"}
    assert client.put(f"/api/v1/restaurants/{restaurant_id}", json=updated).json()["name"] == "Milda Bistro"
    assert client.delete(f"/api/v1/restaurants/{restaurant_id}").status_code == 204
    assert client.get(f"/api/v1/restaurants/{restaurant_id}").status_code == 404


def test_core_workspace_loads_when_optional_instagram_identity_columns_are_absent():
    # Simulate the existing production schema before migration 0019 without
    # changing any user or business data used outside this isolated test DB.
    with engine.begin() as connection:
        connection.exec_driver_sql(
            "ALTER TABLE social_connections DROP COLUMN instagram_client_business_id"
        )
        connection.exec_driver_sql(
            "ALTER TABLE social_connections DROP COLUMN instagram_system_user_id"
        )

    created = client.post("/api/v1/restaurants", json={"name": "Core Workspace Kitchen"})
    assert created.status_code == 201
    assert client.get("/api/v1/restaurants").status_code == 200
    summary = client.get("/api/v1/dashboard/summary")
    assert summary.status_code == 200, summary.text
    assert summary.json()["total_restaurants"] == 1


def test_social_caption_passes_campaign_style_output_schema(monkeypatch):
    captured = {}
    class CaptionFake:
        name, mode = "test", "mock"
        def generate(self, agent, instructions, context):
            captured.update(agent=agent, instructions=instructions, context=context)
            return {"posts": [{"caption": "A grounded caption."}], "hashtags": []}
    monkeypatch.setattr(social_api, "get_provider", lambda: CaptionFake())
    restaurant = client.post("/api/v1/restaurants", json={"name": "Caption Kitchen", "location": "Riga"}).json()
    response = client.post("/api/v1/social/generate-caption", json={"restaurant_id": restaurant["id"], "platform": "instagram"})
    assert response.status_code == 200, response.text
    assert response.json()["caption"] == "A grounded caption."
    assert captured["agent"] == "Social Media"
    assert captured["context"]["agent"]["output_schema"] == AGENT_DEFINITIONS["Social Media"].output_schema
    assert captured["context"]["agent"]["responsibility"] == AGENT_DEFINITIONS["Social Media"].responsibility
    assert captured["context"]["campaign"]["objective"] == "Create an organic Instagram post"


def test_social_caption_returns_safe_provider_diagnostic(monkeypatch):
    class FailedCaption:
        name, mode = "gemini", "live"
        def generate(self, *_args, **_kwargs):
            raise GeminiProviderError(category="invalid_model", public_message="The configured Gemini model is unavailable.",
                status_code=404, error_code="model_not_found", error_type="NOT_FOUND",
                diagnostic_message="Model was not found.", google_code="404")
    monkeypatch.setattr(social_api, "get_provider", lambda: FailedCaption())
    restaurant = client.post("/api/v1/restaurants", json={"name": "Caption Kitchen"}).json()
    response = client.post("/api/v1/social/generate-caption", json={"restaurant_id": restaurant["id"], "platform": "facebook"})
    assert response.status_code == 503
    detail = response.json()["detail"]
    assert detail["category"] == "invalid_model"
    assert detail["message"] == "The configured Gemini model is unavailable."
    assert detail["diagnostic"]["http_status"] == 404
    assert detail["diagnostic"]["message"] == "Model was not found."
    assert "API key" not in response.text


def test_restaurant_assistant_uses_owned_restaurant_menu_and_mocked_ai(monkeypatch):
    captured = {}
    class FakeAI:
        name, mode = "gemini", "live"
        def generate_json(self, feature, instructions, context):
            captured.update(feature=feature, instructions=instructions, context=context)
            return {"answer": "The mushroom toast is listed under Small plates."}
    monkeypatch.setattr(ai_api, "get_ai_service", lambda: FakeAI())
    restaurant = client.post("/api/v1/restaurants", json={"name": "Assistant Kitchen", "brand_tone": "Warm"}).json()
    category = client.post(f"/api/v1/restaurants/{restaurant['id']}/menu/categories", json={"name": "Small plates"}).json()
    client.post(f"/api/v1/restaurants/{restaurant['id']}/menu/items", json={
        "category_id": category["id"], "name": "Mushroom toast", "description": "Sourdough and thyme", "price": 14,
    })
    response = client.post("/api/v1/ai/assistant", json={"restaurant_id": restaurant["id"], "message": "What is on the small plates menu?"})
    assert response.status_code == 200, response.text
    assert response.json()["answer"].startswith("The mushroom toast")
    assert response.json()["provider"] == "gemini" and response.json()["mode"] == "live"
    assert captured["feature"] == "Restaurant Assistant"
    assert captured["context"]["restaurant"]["menu"][0]["name"] == "Mushroom toast"
    assert "Do not invent menu items" in captured["instructions"]


def test_menu_ai_description_requires_restaurant_ownership_and_uses_mocked_response(monkeypatch):
    class FakeAI:
        name, mode = "mock", "mock"
        def generate_json(self, feature, instructions, context):
            assert feature == "Menu AI"
            assert context["menu_item"]["known_ingredients"] == "tomato, basil"
            return {"description": "Fresh tomato and basil, simply prepared."}
    monkeypatch.setattr(ai_api, "get_ai_service", lambda: FakeAI())
    restaurant = client.post("/api/v1/restaurants", json={"name": "Menu AI Kitchen"}).json()
    response = client.post(f"/api/v1/restaurants/{restaurant['id']}/menu/generate-description", json={
        "name": "Tomato toast", "category": "Small plates", "ingredients": "tomato, basil",
    })
    assert response.status_code == 200, response.text
    assert response.json()["description"].startswith("Fresh tomato")
    client.post("/api/v1/auth/logout")
    assert client.post(f"/api/v1/restaurants/{restaurant['id']}/menu/generate-description", json={"name": "Toast"}).status_code == 401


def test_social_image_generation_requires_gemini_configuration(monkeypatch):
    monkeypatch.delenv("GEMINI_API_KEY", raising=False)
    monkeypatch.setenv("OPENAI_API_KEY", "must-not-enable-image-generation")
    restaurant = client.post("/api/v1/restaurants", json={"name": "Image Kitchen"}).json()
    response = client.post("/api/v1/social/generate-image", json={
        "restaurant_id": restaurant["id"], "platform": "instagram", "style": "cinematic", "aspect_ratio": "1:1",
    })
    assert response.status_code == 503
    assert response.json()["detail"]["category"] == "configuration"
    assert "GEMINI_API_KEY" in response.json()["detail"]["message"]


def test_social_image_generation_handles_gemini_quota_failure_safely(monkeypatch, tmp_path):
    class QuotaError(Exception):
        status_code = 429
    class FailedInteractions:
        def create(self, **kwargs):
            raise QuotaError("RESOURCE_EXHAUSTED: quota exceeded for secret provider request")
    class FailedClient:
        def __init__(self, *, api_key, http_options=None):
            assert api_key == "server-only-test-key"
            self.interactions = FailedInteractions()
    monkeypatch.setenv("GEMINI_API_KEY", "server-only-test-key")
    monkeypatch.setattr(social_api, "GENERATED_IMAGE_DIR", tmp_path)
    monkeypatch.setattr(social_api.genai, "Client", FailedClient)
    restaurant = client.post("/api/v1/restaurants", json={"name": "Image Kitchen"}).json()
    response = client.post("/api/v1/social/generate-image", json={
        "restaurant_id": restaurant["id"], "platform": "facebook", "style": "minimalist", "aspect_ratio": "16:9",
    })
    assert response.status_code == 503
    assert response.json()["detail"]["category"] == "quota"
    assert "server-only-test-key" not in response.text
    assert "secret provider request" not in response.text
    assert list(tmp_path.iterdir()) == []


def test_gemini_image_generation_logs_google_400_body_safely(monkeypatch, caplog):
    from types import SimpleNamespace

    provider_message = (
        "The value 'IMAGE' is not supported for 'response_modalities[0]'. "
        "Supported values: 'text', 'image', 'audio', 'video', 'document'."
    )
    response_body = json.dumps({
        "error": {"message": provider_message, "code": "invalid_request"},
        "debug": "server-only-test-key",
        "client_secret": "private-client-secret",
    })

    class GoogleBadRequest(Exception):
        status_code = 400

        def __init__(self):
            self.message = provider_message
            self.response = SimpleNamespace(text=response_body)
            super().__init__("Gemini returned HTTP 400")

    class Interactions:
        def create(self, **_kwargs):
            raise GoogleBadRequest()

    class Client:
        def __init__(self, *, api_key, http_options=None):
            assert api_key == "server-only-test-key"
            self.interactions = Interactions()

    monkeypatch.setenv("GEMINI_API_KEY", "server-only-test-key")
    monkeypatch.setattr(social_api.genai, "Client", Client)
    restaurant = client.post("/api/v1/restaurants", json={"name": "Gemini 400 Kitchen"}).json()

    response = client.post("/api/v1/social/generate-image", json={
        "restaurant_id": restaurant["id"], "platform": "instagram", "style": "minimalist", "aspect_ratio": "1:1",
    })

    assert response.status_code == 503
    assert response.json()["detail"]["category"] == "invalid_request"
    assert provider_message not in response.text
    diagnostic = next(record.message for record in caplog.records if "Gemini image generation failed" in record.message)
    assert provider_message in diagnostic
    assert '"code": "invalid_request"' in diagnostic
    assert "server-only-test-key" not in diagnostic
    assert "private-client-secret" not in diagnostic


@pytest.mark.parametrize(("status_code", "provider_message", "expected_category"), [
    (400, "API key not valid: private-key-value", "authentication"),
    (404, "Model gemini-image-model was not found", "invalid_model"),
    (429, "RESOURCE_EXHAUSTED: quota exceeded", "quota"),
])
def test_gemini_image_generation_classifies_credentials_model_and_quota_errors(
    monkeypatch, status_code, provider_message, expected_category,
):
    class ProviderError(Exception):
        def __init__(self, message):
            self.status_code = status_code
            super().__init__(message)

    class Interactions:
        def create(self, **_kwargs):
            raise ProviderError(provider_message)

    class Client:
        def __init__(self, *, api_key, http_options=None):
            assert api_key == "server-only-test-key"
            self.interactions = Interactions()

    monkeypatch.setenv("GEMINI_API_KEY", "server-only-test-key")
    monkeypatch.setattr(social_api.genai, "Client", Client)
    restaurant = client.post("/api/v1/restaurants", json={"name": "Classified Image Kitchen"}).json()
    response = client.post("/api/v1/social/generate-image", json={
        "restaurant_id": restaurant["id"], "platform": "instagram", "style": "minimalist", "aspect_ratio": "1:1",
    })

    assert response.status_code == 503
    assert response.json()["detail"]["category"] == expected_category
    assert "private-key-value" not in response.text
    assert "server-only-test-key" not in response.text


def test_social_image_generation_classifies_sdk_connection_failure_safely(monkeypatch):
    class APIConnectionError(Exception):
        pass
    class FailedInteractions:
        def create(self, **kwargs):
            raise APIConnectionError("private endpoint details")
    class FailedClient:
        def __init__(self, *, api_key, http_options=None):
            self.interactions = FailedInteractions()
    monkeypatch.setenv("GEMINI_API_KEY", "server-only-test-key")
    monkeypatch.setattr(social_api.genai, "Client", FailedClient)
    restaurant = client.post("/api/v1/restaurants", json={"name": "Network Kitchen"}).json()
    response = client.post("/api/v1/social/generate-image", json={
        "restaurant_id": restaurant["id"], "platform": "instagram", "style": "minimalist", "aspect_ratio": "1:1",
    })
    assert response.status_code == 503
    assert response.json()["detail"]["category"] == "temporary"
    assert "private endpoint details" not in response.text


def test_social_image_generation_timeout_returns_504_without_retrying(monkeypatch, tmp_path, caplog):
    caplog.set_level("INFO", logger="app.main")
    calls = []

    class TimedOutInteractions:
        def create(self, **_kwargs):
            calls.append("gemini")
            raise httpx.ReadTimeout("request timed out for server-only-test-key")

    class Client:
        def __init__(self, *, api_key, http_options):
            assert api_key == "server-only-test-key"
            assert http_options.timeout == social_api.IMAGE_GENERATION_TIMEOUT_SECONDS * 1000
            self.interactions = TimedOutInteractions()

    monkeypatch.setenv("GEMINI_API_KEY", "server-only-test-key")
    monkeypatch.setattr(social_api, "genai", type("Genai", (), {"Client": Client}))
    monkeypatch.setattr(social_api, "GENERATED_IMAGE_DIR", tmp_path)
    restaurant = client.post("/api/v1/restaurants", json={"name": "Timeout Kitchen"}).json()

    response = client.post("/api/v1/social/generate-image", json={
        "restaurant_id": restaurant["id"], "platform": "instagram", "style": "minimalist", "aspect_ratio": "1:1",
    })

    assert response.status_code == 504
    assert response.json()["detail"] == {
        "message": "Gemini image generation timed out. Try again shortly.",
        "category": "timeout",
    }
    assert calls == ["gemini"]
    assert "server-only-test-key" not in caplog.text
    assert any("Gemini image generation traceback=" in record.message for record in caplog.records)
    assert any("Social API request completed" in record.message and "duration_ms=" in record.message for record in caplog.records)


def test_social_image_generation_rejects_invalid_gemini_image_response(monkeypatch, tmp_path):
    class ImageResponse:
        output_image = None
    class FakeInteractions:
        def create(self, **_kwargs):
            return ImageResponse()
    class FakeClient:
        def __init__(self, *, api_key, http_options=None):
            assert api_key == "server-only-test-key"
            self.interactions = FakeInteractions()
    monkeypatch.setenv("GEMINI_API_KEY", "server-only-test-key")
    monkeypatch.setattr(social_api, "GENERATED_IMAGE_DIR", tmp_path)
    monkeypatch.setattr(social_api.genai, "Client", FakeClient)
    restaurant = client.post("/api/v1/restaurants", json={"name": "Invalid Image Kitchen"}).json()

    response = client.post("/api/v1/social/generate-image", json={
        "restaurant_id": restaurant["id"], "platform": "instagram", "style": "minimalist", "aspect_ratio": "1:1",
    })

    assert response.status_code == 503
    assert response.json()["detail"] == {
        "message": "Gemini did not return a usable image. Try again shortly.",
        "category": "provider_response",
    }
    assert list(tmp_path.iterdir()) == []


def test_social_image_generation_returns_structured_storage_error(monkeypatch, tmp_path, caplog):
    png = valid_png_bytes()
    class ImageBlock:
        data = __import__("base64").b64encode(png).decode()
        mime_type = "image/png"
    class ImageResponse:
        output_image = ImageBlock()
    class FakeInteractions:
        def create(self, **_kwargs):
            return ImageResponse()
    class FakeClient:
        def __init__(self, *, api_key, http_options=None):
            assert api_key == "server-only-test-key"
            self.interactions = FakeInteractions()
    monkeypatch.setenv("GEMINI_API_KEY", "server-only-test-key")
    blocked_directory = tmp_path / "not-a-directory"
    blocked_directory.write_text("", encoding="utf-8")
    monkeypatch.setattr(social_api, "GENERATED_IMAGE_DIR", blocked_directory / "generated-images")
    monkeypatch.setattr(social_api.genai, "Client", FakeClient)
    restaurant = client.post("/api/v1/restaurants", json={"name": "Storage Failure Kitchen"}).json()

    response = client.post("/api/v1/social/generate-image", json={
        "restaurant_id": restaurant["id"], "platform": "facebook", "style": "cinematic", "aspect_ratio": "1:1",
    })

    assert response.status_code == 500
    assert response.json()["detail"] == "The generated image could not be saved. Try again."
    failure_log = next(record for record in caplog.records if "Generated image persistence failed" in record.message)
    assert failure_log.exc_info is not None
    assert isinstance(failure_log.exc_info[1], FileExistsError)


def test_social_generated_image_persists_and_is_owner_scoped(monkeypatch, tmp_path):
    png = valid_png_bytes()
    class ImageBlock:
        data = __import__("base64").b64encode(png).decode()
        mime_type = "image/png"
    class ImageResponse:
        output_image = ImageBlock()
    class FakeInteractions:
        def create(self, **kwargs):
            captured["request"] = kwargs
            return ImageResponse()
    class FakeClient:
        def __init__(self, *, api_key, http_options=None):
            captured["api_key"] = api_key
            self.interactions = FakeInteractions()
    captured = {}
    monkeypatch.setenv("GEMINI_API_KEY", "server-only-test-key")
    monkeypatch.setattr(social_api, "GENERATED_IMAGE_DIR", tmp_path)
    monkeypatch.setattr(social_api.genai, "Client", FakeClient)
    restaurant = client.post("/api/v1/restaurants", json={"name": "Milda Kitchen", "restaurant_type": "Bistro", "location": "Riga"}).json()
    generated = client.post("/api/v1/social/generate-image", json={
        "restaurant_id": restaurant["id"], "platform": "instagram", "prompt": "Overhead seasonal pasta",
        "style": "professional_food_photography", "aspect_ratio": "4:5",
    })
    assert generated.status_code == 200, generated.text
    image = generated.json()
    assert image["provider"] == "gemini" and image["model"] == "gemini-3.1-flash-image"
    assert captured["api_key"] == "server-only-test-key"
    assert captured["request"]["model"] == "gemini-3.1-flash-image"
    assert captured["request"]["response_modalities"] == ["image"]
    assert captured["request"]["response_format"] == {"type": "image", "aspect_ratio": "4:5"}
    assert captured["request"]["timeout"] == social_api.IMAGE_GENERATION_TIMEOUT_SECONDS
    assert "Milda Kitchen" in captured["request"]["input"]
    assert "Instagram" in captured["request"]["input"]
    assert "Overhead seasonal pasta" in captured["request"]["input"]
    image_file = tmp_path / f"{image['id']}.png"
    assert image_file.read_bytes() == png
    with TestingSession() as db:
        stored = db.get(GeneratedImage, image["id"])
        assert stored and stored.owner_user_id == 1 and stored.restaurant_id == restaurant["id"]
    saved = client.post("/api/v1/social/posts", json={
        "restaurant_id": restaurant["id"], "platform": "instagram", "caption": "Seasonal pasta",
        "image_url": image["image_url"],
    })
    assert saved.status_code == 201 and saved.json()["image_url"] == image["image_url"]
    fetched = client.get(image["image_url"])
    assert fetched.status_code == 200 and fetched.content == png
    assert fetched.headers["cache-control"] == "private, no-store"
    assert client.get(f"/uploads/generated-images/{image['id']}.png").status_code == 404

    # A missing session cannot generate or read images.
    client.post("/api/v1/auth/logout")
    unauthenticated = client.post("/api/v1/social/generate-image", json={
        "restaurant_id": restaurant["id"], "platform": "instagram", "style": "cinematic", "aspect_ratio": "1:1",
    })
    assert unauthenticated.status_code == 401

    other = client.post("/api/v1/auth/register", json={"email": "image-other@example.com", "password": "another-long-password-123"})
    assert other.status_code == 201
    assert client.get(image["image_url"]).status_code == 404
    other_restaurant = client.post("/api/v1/restaurants", json={"name": "Other Kitchen"}).json()
    rejected_reference = client.post("/api/v1/social/posts", json={
        "restaurant_id": other_restaurant["id"], "platform": "instagram", "caption": "Private asset",
        "image_url": image["image_url"],
    })
    assert rejected_reference.status_code == 404


def test_product_agents_execute_individually_and_persist(monkeypatch):
    class ProductFake:
        name, mode = "test", "mock"
        def generate(self, agent, instructions, context):
            from app.agents.product_agents import PRODUCT_AGENTS
            slug = next(k for k, v in PRODUCT_AGENTS.items() if v["name"] == agent)
            defaults = {"str": "Grounded draft", "list": [], "bool": True, "num": 91}
            return {key: defaults[kind] for key, kind in PRODUCT_AGENTS[slug]["schema"].items()}
    monkeypatch.setattr("app.api.agents.get_provider", lambda: ProductFake())
    restaurant = client.post("/api/v1/restaurants", json={"name": "Agent Kitchen", "location": "Riga"}).json()
    agents = client.get("/api/v1/agents").json()
    assert len(agents) == 8
    shared = {"objective": "Grow awareness", "target_audience": "Local diners", "brief": "Lunch campaign",
              "platform": "instagram", "language": "English", "start_date": "2026-11-11", "end_date": "2026-12-11",
              "budget": 300, "location": "Riga", "website": "", "description": "Seasonal food", "brand_tone": "Warm",
              "content_bundle": {"caption": "Lunch"}}
    for agent in agents:
        response = client.post(f"/api/v1/agents/{agent['slug']}/execute", json={"restaurant_id": restaurant["id"], "inputs": shared})
        assert response.status_code == 200, response.text
        assert response.json()["status"] == "completed"
        assert response.json()["output"]
        if agent["slug"] == "campaign-manager":
            allocation = response.json()["output"]["budget_allocation"]
            assert all(isinstance(item, dict) and isinstance(item.get("channel"), str) and isinstance(item.get("amount"), (int, float)) for item in allocation)
            assert sum(item["amount"] for item in allocation) == pytest.approx(shared["budget"])
    history = client.get(f"/api/v1/agents/executions?restaurant_id={restaurant['id']}").json()
    assert len(history) == 8


@pytest.mark.parametrize("allocation", [
    None,
    {"channel": "Social", "amount": 90},
    {"Social": 60, "Content": 40},
    {"items": [{"name": "Content", "budget": "20"}, {"channel": "Social", "amount": 80}]},
    "malformed",
    [{"channel": "", "amount": 30}, {"channel": "Social", "amount": "not-a-number"}],
])
def test_campaign_manager_normalizes_missing_and_malformed_budget_allocations(allocation):
    from app.agents.product_agents import validate_product_output

    result = {"campaign_name": "Local launch", "objective": "Grow awareness", "audience": "Local diners",
              "milestones": [], "status": "draft"}
    if allocation != "missing":
        result["budget_allocation"] = allocation
    normalized = validate_product_output("campaign-manager", result, {"budget": 123.45})["budget_allocation"]

    assert normalized
    assert all(set(item) == {"channel", "amount"} for item in normalized)
    assert all(isinstance(item["channel"], str) and item["channel"].strip() for item in normalized)
    assert all(isinstance(item["amount"], (int, float)) and item["amount"] >= 0 for item in normalized)
    assert sum(item["amount"] for item in normalized) == pytest.approx(123.45)


def test_campaign_manager_missing_budget_allocation_uses_campaign_budget():
    from app.agents.product_agents import validate_product_output

    normalized = validate_product_output("campaign-manager", {
        "campaign_name": "Local launch", "objective": "Grow awareness", "audience": "Local diners",
        "milestones": [], "status": "draft",
    }, {"budget": 0})["budget_allocation"]
    assert normalized == [
        {"channel": "Content production", "amount": 0.0},
        {"channel": "Local promotion", "amount": 0.0},
    ]


def test_campaign_manager_workflow_uses_actual_budget_when_model_returns_object(monkeypatch):
    from app.api import agents as agents_api
    from app.agents.product_agents import PRODUCT_AGENTS

    class ProviderWithMalformedAllocation:
        name, mode = "test", "mock"
        def generate(self, agent, _instructions, _context):
            slug = next(key for key, definition in PRODUCT_AGENTS.items() if definition["name"] == agent)
            defaults = {"str": "Draft", "list": [], "bool": True, "num": 90}
            result = {key: defaults[kind] for key, kind in PRODUCT_AGENTS[slug]["schema"].items()}
            if slug == "campaign-manager":
                result["budget_allocation"] = {"Content": 20, "Local promotion": 80}
            return result

    monkeypatch.setattr(agents_api, "get_provider", lambda: ProviderWithMalformedAllocation())
    restaurant = client.post("/api/v1/restaurants", json={"name": "Budget Workflow Kitchen"}).json()
    response = client.post("/api/v1/agents/workflow", json={
        "restaurant_id": restaurant["id"], "inputs": {
            "objective": "Grow visits", "target_audience": "Local diners", "budget": 225.50,
        },
    })

    assert response.status_code == 200, response.text
    body = response.json()
    assert body["status"] == "completed"
    allocation = body["results"]["campaign-manager"]["budget_allocation"]
    assert all(isinstance(item, dict) and isinstance(item["amount"], (int, float)) for item in allocation)
    assert sum(item["amount"] for item in allocation) == pytest.approx(225.50)


def test_designer_agent_generates_and_stores_gemini_image_from_its_prompt(monkeypatch, tmp_path):
    from app.api import agents as agents_api

    png = valid_png_bytes()
    captured = {}

    class LiveGeminiTextProvider:
        name, mode = "gemini", "live"
        def generate(self, agent, _instructions, _context):
            assert agent == "Designer"
            return {"concepts": ["Seasonal menu hero"], "image_prompts": ["Photorealistic seasonal pasta on a Riga cafe table"],
                    "image_generated": False, "provider_status": "prompt"}

    class ImageData:
        data = __import__("base64").b64encode(png).decode()
        mime_type = "image/png"

    class ImageResponse:
        output_image = ImageData()

    class Interactions:
        def create(self, **kwargs):
            captured["request"] = kwargs
            return ImageResponse()

    class Client:
        def __init__(self, *, api_key, http_options=None):
            captured["key"] = api_key
            self.interactions = Interactions()

    monkeypatch.setenv("GEMINI_API_KEY", "server-only-image-test-key")
    monkeypatch.setattr(agents_api, "get_provider", lambda: LiveGeminiTextProvider())
    monkeypatch.setattr(social_api, "GENERATED_IMAGE_DIR", tmp_path)
    monkeypatch.setattr(social_api.genai, "Client", Client)
    restaurant = client.post("/api/v1/restaurants", json={"name": "Designer Kitchen", "brand_tone": "Warm"}).json()

    response = client.post("/api/v1/agents/designer/execute", json={
        "restaurant_id": restaurant["id"],
        "inputs": {"brief": "Create a seasonal dish hero", "platform": "instagram", "brand_tone": "Warm"},
    })

    assert response.status_code == 200, response.text
    execution = response.json()
    output = execution["output"]
    assert execution["status"] == "completed" and execution["mode"] == "live"
    assert output["image_generated"] is True
    assert output["image_url"].startswith("/api/v1/social/images/")
    assert output["provider"] == "gemini" and output["model"] == "gemini-3.1-flash-image"
    assert output["provider_status"] == "Generated with Gemini and saved to your workspace."
    assert captured["key"] == "server-only-image-test-key"
    assert captured["request"]["model"] == "gemini-3.1-flash-image"
    assert captured["request"]["input"] == output["image_prompts"][0]
    assert list(tmp_path.glob("*.png"))
    fetched = client.get(output["image_url"])
    assert fetched.status_code == 200 and fetched.content == png


def test_designer_simulation_and_missing_image_key_never_claim_generation(monkeypatch):
    from app.api import agents as agents_api

    simulated = client.post("/api/v1/restaurants", json={"name": "Simulation Kitchen"}).json()
    simulation_response = client.post("/api/v1/agents/designer/execute", json={
        "restaurant_id": simulated["id"], "inputs": {"brief": "Seasonal dish", "platform": "instagram", "brand_tone": "Warm"},
    })
    assert simulation_response.status_code == 200
    assert simulation_response.json()["output"]["image_generated"] is False
    assert simulation_response.json()["output"]["provider_status"] == "Simulation mode; no actual image was generated."

    class LiveGeminiTextProvider:
        name, mode = "gemini", "live"
        def generate(self, *_args):
            return {"concepts": [], "image_prompts": ["A restaurant table"], "image_generated": False, "provider_status": "prompt"}

    monkeypatch.setattr(agents_api, "get_provider", lambda: LiveGeminiTextProvider())
    monkeypatch.delenv("GEMINI_API_KEY", raising=False)
    missing_key = client.post("/api/v1/agents/designer/execute", json={
        "restaurant_id": simulated["id"], "inputs": {"brief": "Seasonal dish", "platform": "instagram", "brand_tone": "Warm"},
    })
    assert missing_key.status_code == 200
    assert missing_key.json()["status"] == "failed"
    assert missing_key.json()["output"]["image_generated"] is False
    assert "GEMINI_API_KEY" in missing_key.json()["output"]["provider_status"]


@pytest.mark.skipif(os.getenv("RUN_LIVE_GEMINI_IMAGE_TEST") != "1", reason="Set RUN_LIVE_GEMINI_IMAGE_TEST=1 to make one real Gemini image request.")
def test_live_gemini_image_generation_saves_and_serves_real_image(monkeypatch, tmp_path):
    from io import BytesIO
    from PIL import Image

    assert os.getenv("GEMINI_API_KEY", "").strip(), "GEMINI_API_KEY must be configured for the live image smoke test."
    monkeypatch.setattr(social_api, "GENERATED_IMAGE_DIR", tmp_path)
    restaurant = client.post("/api/v1/restaurants", json={"name": "Gemini Image Smoke Test", "restaurant_type": "Cafe"}).json()
    response = client.post("/api/v1/social/generate-image", json={
        "restaurant_id": restaurant["id"], "platform": "instagram",
        "prompt": "A single golden croissant on a white ceramic plate, natural cafe window light, no lettering",
        "style": "professional_food_photography", "aspect_ratio": "1:1",
    })

    assert response.status_code == 200, response.text
    generated = response.json()
    assert generated["provider"] == "gemini" and generated["model"] == social_api.IMAGE_MODEL
    assert generated["image_url"].startswith("/api/v1/social/images/")
    assert list(tmp_path.iterdir())
    served = client.get(generated["image_url"])
    assert served.status_code == 200
    with Image.open(BytesIO(served.content)) as image:
        image.verify()


def test_agent_workflow_retains_successes_when_one_agent_fails(monkeypatch):
    class PartialFake:
        name, mode = "test", "mock"
        def generate(self, agent, instructions, context):
            if agent == "Designer": raise RuntimeError("design unavailable")
            from app.agents.product_agents import PRODUCT_AGENTS
            slug = next(k for k, v in PRODUCT_AGENTS.items() if v["name"] == agent)
            defaults = {"str": "Draft", "list": [], "bool": False, "num": 88}
            return {key: defaults[kind] for key, kind in PRODUCT_AGENTS[slug]["schema"].items()}
    monkeypatch.setattr("app.api.agents.get_provider", lambda: PartialFake())
    restaurant = client.post("/api/v1/restaurants", json={"name": "Partial Kitchen"}).json()
    response = client.post("/api/v1/agents/workflow", json={"restaurant_id": restaurant["id"], "inputs": {"objective": "Grow awareness"}})
    assert response.status_code == 200
    body = response.json()
    assert body["status"] == "partial_failure"
    assert len(body["executions"]) == 8
    assert body["executions"][0]["status"] == "completed"
    assert body["executions"][2]["status"] == "failed"
    assert body["executions"][-1]["agent"] == "Quality Assurance"


def test_mock_provider_runs_new_agent_workflow_and_review_response():
    restaurant = client.post("/api/v1/restaurants", json={"name": "Mock Kitchen", "location": "Riga"}).json()
    response = client.post("/api/v1/agents/workflow", json={"restaurant_id": restaurant["id"], "inputs": {"objective": "Grow awareness"}})
    assert response.status_code == 200
    body = response.json()
    assert body["status"] == "completed"
    assert all(run["provider"] == "mock" and run["status"] == "completed" for run in body["executions"])
    assert body["results"]["designer"]["image_generated"] is False
    assert body["results"]["data-analyst"]["limitations"]
    review = client.post("/api/v1/reviews", json={"restaurant_id": restaurant["id"], "customer_name": "Guest", "rating": 4, "comment": "Good"}).json()
    suggestion = client.post(f"/api/v1/reviews/{review['id']}/suggest-response")
    assert suggestion.status_code == 200 and suggestion.json()["saved"] is False


def test_async_agent_workflow_completes_and_is_pollable():
    restaurant = client.post("/api/v1/restaurants", json={"name": "Async Workflow Kitchen"}).json()
    started = client.post("/api/v1/agents/workflow/async", json={"restaurant_id": restaurant["id"], "inputs": {"objective": "Grow awareness"}})
    assert started.status_code == 202, started.text
    workflow_id = started.json()["workflow_id"]
    result = client.get(f"/api/v1/agents/workflow/{workflow_id}")
    assert result.status_code == 200, result.text
    body = result.json()
    assert body["status"] == "completed"
    assert len(body["executions"]) == 8
    assert all(execution["status"] == "completed" for execution in body["executions"])


def test_async_agent_workflow_reports_provider_failure_without_success_claim(monkeypatch):
    class PartialFake:
        name, mode = "test", "mock"
        def generate(self, agent, instructions, context):
            if agent == "Designer":
                raise RuntimeError("design unavailable")
            from app.agents.product_agents import PRODUCT_AGENTS
            slug = next(key for key, value in PRODUCT_AGENTS.items() if value["name"] == agent)
            defaults = {"str": "Draft", "list": [], "bool": False, "num": 88}
            return {key: defaults[kind] for key, kind in PRODUCT_AGENTS[slug]["schema"].items()}

    monkeypatch.setattr("app.api.agents.get_provider", lambda: PartialFake())
    restaurant = client.post("/api/v1/restaurants", json={"name": "Async Failure Kitchen"}).json()
    started = client.post("/api/v1/agents/workflow/async", json={"restaurant_id": restaurant["id"], "inputs": {"objective": "Grow awareness"}})
    assert started.status_code == 202, started.text
    result = client.get(f"/api/v1/agents/workflow/{started.json()['workflow_id']}")
    assert result.status_code == 200, result.text
    body = result.json()
    assert body["status"] == "partial_failure"
    assert len(body["executions"]) == 8
    failed = next(run for run in body["executions"] if run["agent"] == "Designer")
    assert failed["status"] == "failed"
    assert failed["error"] == "design unavailable"
    assert body["results"]["designer"]["status"] == "failed"


def test_reviews_reservations_analytics_qr_and_owner_isolation():
    restaurant = client.post("/api/v1/restaurants", json={"name": "Operations Kitchen"}).json()
    review = client.post("/api/v1/reviews", json={"restaurant_id": restaurant["id"], "customer_name": "Guest", "rating": 5, "comment": "Lovely"})
    assert review.status_code == 201
    saved_review = client.put(f"/api/v1/reviews/{review.json()['id']}/response", json={"response": "Thank you"})
    assert saved_review.json()["response"] == "Thank you"
    reservation = client.post("/api/v1/reservations", json={"restaurant_id": restaurant["id"], "customer_name": "Guest", "contact": "guest@example.com", "starts_at": "2026-12-01T18:00:00Z", "guests": 3})
    assert reservation.status_code == 201
    assert client.put(f"/api/v1/reservations/{reservation.json()['id']}/status", json={"status": "cancelled"}).json()["status"] == "cancelled"
    analytics = client.get("/api/v1/analytics/summary").json()
    assert analytics["reviews"] == 1 and analytics["average_rating"] == 5.0
    assert analytics["external_reach"] is None
    assert client.get(f"/api/v1/public/restaurants/{restaurant['id']}/qr.png").headers["content-type"] == "image/png"
    client.post("/api/v1/auth/logout")
    client.post("/api/v1/auth/login", json={"email": "suite@example.com", "password": "suite-test-password-123"})
    other = client.post("/api/v1/auth/register", json={"email": "second-ops@example.com", "password": "another-long-password-123"})
    assert other.status_code == 201
    assert client.get(f"/api/v1/reviews?restaurant_id={restaurant['id']}").status_code == 404
    assert client.get(f"/api/v1/reservations?restaurant_id={restaurant['id']}").status_code == 404
    assert client.get(f"/api/v1/agents/executions?restaurant_id={restaurant['id']}").status_code == 404


def test_campaign_update_and_delete_preserve_owner_scope():
    restaurant = client.post("/api/v1/restaurants", json={"name": "Campaign CRUD Kitchen"}).json()
    body = {"restaurant_id": restaurant["id"], "name": "Seasonal awareness", "objective": "Increase neighborhood visits", "target_audience": "Nearby diners", "budget": 200, "start_date": "2026-11-01", "end_date": "2026-11-30"}
    campaign = client.post("/api/v1/campaigns", json=body).json()
    updated = client.put(f"/api/v1/campaigns/{campaign['id']}", json={**body, "name": "Updated seasonal awareness"})
    assert updated.status_code == 200 and updated.json()["name"] == "Updated seasonal awareness"
    client.post("/api/v1/auth/logout")
    client.post("/api/v1/auth/register", json={"email": "campaign-other@example.com", "password": "another-long-password-123"})
    assert client.delete(f"/api/v1/campaigns/{campaign['id']}").status_code == 404


def test_user_data_isolation_covers_restaurants_campaigns_and_dashboard():
    with TestingSession() as db:
        legacy = Restaurant(name="Unassigned legacy record")
        db.add(legacy)
        db.commit()
        legacy_id = legacy.id

    assert client.get("/api/v1/restaurants").json() == []
    assert client.get(f"/api/v1/restaurants/{legacy_id}").status_code == 404

    owned = client.post("/api/v1/restaurants", json={"name": "Private Kitchen"}).json()
    campaign_payload = {
        "restaurant_id": owned["id"],
        "name": "Private campaign",
        "objective": "Keep this campaign private",
        "target_audience": "Nearby diners",
        "budget": 500,
        "start_date": "2026-06-01",
        "end_date": "2026-06-30",
    }
    campaign = client.post("/api/v1/campaigns", json=campaign_payload)
    assert campaign.status_code == 201
    first_user_campaign = campaign.json()

    second_user = client.post(
        "/api/v1/auth/register",
        json={"email": "second-owner@example.com", "password": "another-long-test-password"},
    )
    assert second_user.status_code == 201
    assert client.get("/api/v1/restaurants").json() == []
    assert client.get(f"/api/v1/restaurants/{owned['id']}").status_code == 404
    assert client.put(f"/api/v1/restaurants/{owned['id']}", json={"name": "Hijack Attempt"}).status_code == 404
    assert client.delete(f"/api/v1/restaurants/{owned['id']}").status_code == 404
    assert client.get("/api/v1/campaigns").json() == []
    assert client.get(f"/api/v1/campaigns/{first_user_campaign['id']}").status_code == 404
    assert client.get(f"/api/v1/campaigns/runs/{first_user_campaign['run_id']}").status_code == 404
    assert client.post(f"/api/v1/campaigns/{first_user_campaign['id']}/retry").status_code == 404
    assert client.post("/api/v1/campaigns", json=campaign_payload).status_code == 404
    summary = client.get("/api/v1/dashboard/summary").json()
    assert summary["total_restaurants"] == 0
    assert summary["total_campaigns"] == 0

    second_owned = client.post("/api/v1/restaurants", json={"name": "Second User Kitchen"}).json()
    assert [item["id"] for item in client.get("/api/v1/restaurants").json()] == [second_owned["id"]]

    client.post("/api/v1/auth/logout")
    first_login = client.post(
        "/api/v1/auth/login",
        json={"email": "suite@example.com", "password": "suite-test-password-123"},
    )
    assert first_login.status_code == 200
    assert [item["id"] for item in client.get("/api/v1/restaurants").json()] == [owned["id"]]
    assert [item["id"] for item in client.get("/api/v1/campaigns").json()] == [first_user_campaign["id"]]
    with TestingSession() as db:
        assert db.get(Restaurant, legacy_id) is not None, "Legacy rows remain preserved for an explicit ownership migration."

def test_restaurant_validation():
    assert client.post("/api/v1/restaurants", json={"name": "x"}).status_code == 422


def test_restaurant_profile_upload_menu_and_social_draft_workflow(monkeypatch, tmp_path):
    restaurant = client.post("/api/v1/restaurants", json={
        "name": "Sample Trattoria", "restaurant_type": "Italian", "address": "12 Market Street",
        "phone": "+1 555 0123", "status": "active", "opening_hours": {"monday": "09:00-21:00"},
    }).json()
    rid = restaurant["id"]
    assert restaurant["address"] == "12 Market Street"
    monkeypatch.setattr(uploads_api, "UPLOAD_DIR", tmp_path)
    static_route = next(route for route in app.routes if getattr(route, "name", None) == "uploads")
    monkeypatch.setattr(static_route.app, "directory", str(tmp_path))
    monkeypatch.setattr(static_route.app, "all_directories", [str(tmp_path)])
    png_header = b"\x89PNG\r\n\x1a\n" + b"sample-image"
    image = client.post(f"/api/v1/restaurants/{rid}/images?kind=cover", files={"file": ("cover.png", png_header, "image/png")})
    assert image.status_code == 200
    assert client.get(image.json()["url"]).content == png_header
    assert client.post(f"/api/v1/restaurants/{rid}/images?kind=cover", files={"file": ("bad.png", b"<svg/>", "image/png")}).status_code == 415
    category = client.post(f"/api/v1/restaurants/{rid}/menu/categories", json={"name": "Pasta"})
    assert category.status_code == 201
    cid = category.json()["id"]
    created = client.post(f"/api/v1/restaurants/{rid}/menu/items", json={"category_id": cid, "name": "Rigatoni", "description": "Tomato and basil", "price": 18.5, "currency": "USD"})
    assert created.status_code == 201
    item = created.json()
    item["available"] = False
    assert client.put(f"/api/v1/restaurants/{rid}/menu/items/{item['id']}", json=item).status_code == 200
    assert client.get(f"/api/v1/public/restaurants/{rid}/menu").json()["items"] == []
    item["available"] = True
    client.put(f"/api/v1/restaurants/{rid}/menu/items/{item['id']}", json=item)
    assert client.get(f"/api/v1/public/restaurants/{rid}/menu").json()["items"][0]["name"] == "Rigatoni"
    caption = client.post("/api/v1/social/generate-caption", json={"restaurant_id": rid, "platform": "instagram"})
    assert caption.status_code == 200 and "caption" in caption.json()
    draft = client.post("/api/v1/social/posts", json={"restaurant_id": rid, "platform": "instagram", "caption": caption.json()["caption"]})
    assert draft.status_code == 201 and draft.json()["status"] == "draft"
    exported = client.get(f"/api/v1/social/posts/{draft.json()['id']}/export")
    assert exported.status_code == 200 and "Rigatoni" not in exported.text
    assert client.get("/api/v1/social/connections").json()["instagram"]["connected"] is False
    summary = client.get("/api/v1/dashboard/summary").json()
    assert summary["total_menu_items"] == 1 and summary["total_social_drafts"] == 1


def test_meta_setup_state_oauth_and_page_tokens_stay_server_side(monkeypatch):
    restaurant = client.post("/api/v1/restaurants", json={"name": "Meta Kitchen"}).json()
    for name in ("META_APP_ID", "META_APP_SECRET", "META_REDIRECT_URL", "META_GRAPH_API_VERSION", "META_TOKEN_ENCRYPTION_KEY"):
        monkeypatch.delenv(name, raising=False)
    status = client.get("/api/v1/social/connections").json()
    assert status["facebook"]["status"] == "setup_required"
    assert client.get("/api/v1/social/meta/connect").status_code == 503

    monkeypatch.setenv("META_APP_ID", "test-app")
    monkeypatch.setenv("META_APP_SECRET", "test-app-secret")
    monkeypatch.setenv("META_REDIRECT_URL", "http://localhost:8000/api/v1/social/meta/callback")
    monkeypatch.setenv("META_GRAPH_API_VERSION", "v22.0")
    monkeypatch.setenv("META_TOKEN_ENCRYPTION_KEY", "test-encryption-key")
    auth_url = client.get("/api/v1/social/meta/connect").json()["authorization_url"]
    assert "pages_manage_posts" in auth_url and "instagram_content_publish" in auth_url

    with TestingSession() as db:
        owner_id = db.scalar(select(Restaurant.owner_user_id).where(Restaurant.id == restaurant["id"]))
        db.add(SocialConnection(owner_user_id=owner_id, user_token=social_api.encrypt_token("user-secret-token")))
        db.commit()

    def fake_meta(method, path, *, params=None, data=None, timeout=25):
        assert "user-secret-token" in (params or {}).values()
        return {"data": [{"id": "page-1", "name": "Meta Kitchen Page", "access_token": "page-secret-token",
                          "instagram_business_account": {"id": "ig-1", "username": "meta_kitchen"}}]}
    monkeypatch.setattr(social_api, "meta_request", fake_meta)
    pages = client.get("/api/v1/social/meta/pages")
    assert pages.status_code == 200
    assert pages.json()[0]["instagram"]["id"] == "ig-1"
    assert "page-secret-token" not in pages.text
    selected = client.post("/api/v1/social/meta/select", json={"page_id": "page-1", "instagram_id": "ig-1"})
    assert selected.status_code == 200 and selected.json()["instagram"]["connected"] is True
    assert "page-secret-token" not in selected.text
    with TestingSession() as db:
        connection = db.scalar(select(SocialConnection))
        assert connection.page_token != "page-secret-token"
        assert social_api.decrypt_token(connection.page_token) == "page-secret-token"


def test_instagram_unified_login_state_exchange_account_lookup_and_token_storage(monkeypatch):
    client.post("/api/v1/restaurants", json={"name": "Instagram Unified Login Kitchen"})
    monkeypatch.setenv("META_APP_ID", "unified-app")
    monkeypatch.setenv("META_APP_SECRET", "private-app-secret")
    monkeypatch.setenv("META_INSTAGRAM_UNIFIED_CONFIG_ID", "1481217723919007")
    monkeypatch.setenv("META_INSTAGRAM_REDIRECT_URL", "https://restaurantai-1.onrender.com/api/v1/social/instagram/callback")
    monkeypatch.setenv("FRONTEND_PUBLIC_URL", "https://restaurantai-1nh7.vercel.app")
    monkeypatch.setenv("META_GRAPH_API_VERSION", "v27.0")
    monkeypatch.setenv("META_TOKEN_ENCRYPTION_KEY", "test-encryption-key")
    response = client.get("/api/v1/social/instagram/connect")
    assert response.status_code == 200
    from urllib.parse import parse_qs, urlsplit
    auth = urlsplit(response.json()["authorization_url"])
    params = parse_qs(auth.query)
    assert auth.scheme == "https" and auth.netloc == "www.facebook.com" and auth.path == "/v27.0/dialog/oauth"
    assert params["client_id"] == ["unified-app"]
    assert params["config_id"] == ["1481217723919007"]
    assert params["response_type"] == ["code"]
    assert params["override_default_response_type"] == ["true"]
    assert "scope" not in params and "enable_fb_login" not in params
    expected_redirect = "https://restaurantai-1.onrender.com/api/v1/social/instagram/callback"
    assert params["redirect_uri"] == [expected_redirect]
    state = params["state"][0]
    encoded_state = state.split(".")[0]
    decoded = json.loads(base64.urlsafe_b64decode(encoded_state + "=" * (-len(encoded_state) % 4)))
    assert decoded["purpose"] == "instagram_business" and decoded["user_id"] > 0
    invalid = client.get("/api/v1/social/instagram/callback", params={"state": "invalid", "code": "x"}, follow_redirects=False)
    assert invalid.status_code == 307 and "meta_error=invalid_state" in invalid.headers["location"]

    calls = []
    def fake_meta(method, path, *, params=None, data=None, timeout=25):
        calls.append((method, path, params, data))
        if path == "oauth/access_token":
            assert method == "GET"
            assert "redirect_uri" not in params and params["code"] == "temporary-code"
            assert params["client_id"] == "unified-app" and params["client_secret"] == "private-app-secret"
            return {"access_token": "unified-user-token", "expires_in": 5184000}
        if path == "me":
            assert method == "GET" and params["fields"] == "id,client_business_id"
            assert params["access_token"] == "unified-user-token"
            return {"id": "system-user-55", "client_business_id": "business-55"}
        assert path == "me/assigned_instagram_accounts"
        assert method == "GET" and params["fields"] == "id,username"
        assert params["access_token"] == "unified-user-token"
        return {"data": [{"id": "770", "username": "instagram_kitchen"}]}

    monkeypatch.setattr(social_api, "meta_request", fake_meta)
    callback = client.get("/api/v1/social/instagram/callback", params={"state": state, "code": "temporary-code"}, follow_redirects=False)
    assert callback.status_code == 307 and "instagram_connected=1" in callback.headers["location"]
    assert callback.headers["location"].startswith(
        "https://restaurantai-1nh7.vercel.app/?section=Social%20Media&instagram_connected=1"
    )
    assert [call[1] for call in calls] == ["oauth/access_token", "me", "me/assigned_instagram_accounts"]
    replay = client.get("/api/v1/social/instagram/callback", params={"state": state, "code": "temporary-code"}, follow_redirects=False)
    assert replay.status_code == 307 and "meta_error=invalid_state" in replay.headers["location"]
    with TestingSession() as db:
        connection = db.scalar(select(SocialConnection))
        assert connection.instagram_token != "unified-user-token"
        assert social_api.decrypt_token(connection.instagram_token) == "unified-user-token"
        assert connection.instagram_id == "770" and connection.instagram_username == "instagram_kitchen"
        assert connection.instagram_client_business_id == "business-55"
        assert connection.instagram_system_user_id == "system-user-55"
        assert connection.instagram_token_expires_at is not None
        assert connection.instagram_token_expires_at.replace(tzinfo=timezone.utc) > datetime.now(timezone.utc)
    status = client.get("/api/v1/social/connections").json()
    assert status["instagram"]["connected"] is True and status["instagram"]["account"] == "@instagram_kitchen"
    assert status["instagram_token_expiry_status"] == "known"
    assert "expires at" in status["instagram"]["message"]
    assert client.delete("/api/v1/social/meta/connect").status_code == 204
    assert client.get("/api/v1/social/connections").json()["instagram"]["connected"] is True
    assert client.delete("/api/v1/social/instagram/connect").status_code == 204
    assert client.get("/api/v1/social/connections").json()["instagram"]["connected"] is False
    with TestingSession() as db:
        connection = db.scalar(select(SocialConnection))
        assert connection.instagram_client_business_id == "" and connection.instagram_system_user_id == ""


def test_instagram_token_expiry_parser_uses_only_explicit_meta_fields():
    now = datetime(2026, 11, 22, tzinfo=timezone.utc)
    assert social_api._token_expiry_from_response({}, now=now) is None
    assert social_api._token_expiry_from_response({"expires_in": 0}, now=now) == now
    assert social_api._token_expiry_from_response({"expires_in": "3600"}, now=now) == now + timedelta(hours=1)
    assert social_api._token_expiry_from_response({"expires_at": 1795305600}, now=now) == datetime.fromtimestamp(1795305600, tz=timezone.utc)


def test_instagram_unified_token_exchange_and_assigned_accounts_use_meta_graph(monkeypatch):
    monkeypatch.setenv("META_GRAPH_API_VERSION", "v27.0")
    calls = []

    def fake_request(method, url, *, params=None, data=None, timeout=25):
        calls.append((method, url, params))
        return httpx.Response(200, json={"access_token": "safe-test-token"})

    monkeypatch.setattr(social_api.httpx, "request", fake_request)
    social_api.meta_request("GET", "oauth/access_token", params={"code": "one-time-code"})
    social_api._instagram_account_from_token({}, "unified-user-token")

    assert calls[0][1] == "https://graph.facebook.com/v27.0/oauth/access_token"
    assert calls[1][1] == "https://graph.facebook.com/v27.0/me/assigned_instagram_accounts"


def test_instagram_oauth_access_log_filter_removes_callback_query():
    for callback_path in ("instagram", "meta"):
        state = f"private-{callback_path}-oauth-state"
        code = f"private-{callback_path}-authorization-code"
        path = f"/api/v1/social/{callback_path}/callback?state={state}&code={code}"
        record = logging.LogRecord(
            "uvicorn.access", logging.INFO, __file__, 1, '%s - "%s %s HTTP/%s" %d',
            ("127.0.0.1", "GET", path, "1.1", 307), None,
        )

        assert social_api.InstagramOAuthAccessLogFilter().filter(record)
        assert record.args[2] == f"/api/v1/social/{callback_path}/callback"
        assert state not in record.getMessage() and code not in record.getMessage()


def test_instagram_unified_login_callback_keeps_unknown_expiry(monkeypatch):
    client.post("/api/v1/restaurants", json={"name": "Instagram Account Kitchen"})
    monkeypatch.setenv("META_APP_ID", "unified-app")
    monkeypatch.setenv("META_APP_SECRET", "private-app-secret")
    monkeypatch.setenv("META_INSTAGRAM_UNIFIED_CONFIG_ID", "selected-config")
    monkeypatch.setenv("META_INSTAGRAM_REDIRECT_URL", "http://localhost:8000/api/v1/social/instagram/callback")
    monkeypatch.setenv("META_GRAPH_API_VERSION", "v27.0")
    monkeypatch.setenv("META_TOKEN_ENCRYPTION_KEY", "test-encryption-key")
    auth = client.get("/api/v1/social/instagram/connect").json()["authorization_url"]
    from urllib.parse import parse_qs, urlsplit
    state = parse_qs(urlsplit(auth).query)["state"][0]
    calls = []

    def fake_meta(method, path, *, params=None, data=None, timeout=25):
        calls.append((method, path, params))
        if path == "oauth/access_token":
            return {"access_token": "unified-token"}
        if path == "me":
            return {"id": "system-user-66", "client_business_id": "business-66"}
        if path == "me/assigned_instagram_accounts":
            return {"data": [{"id": "881", "username": "fallback_kitchen"}]}
        raise AssertionError(f"Unexpected Meta request: {path}")

    monkeypatch.setattr(social_api, "meta_request", fake_meta)
    callback = client.get("/api/v1/social/instagram/callback", params={"state": state, "code": "one-time-code"}, follow_redirects=False)
    assert callback.status_code == 307 and "instagram_connected=1" in callback.headers["location"]
    assert [call[1] for call in calls] == ["oauth/access_token", "me", "me/assigned_instagram_accounts"]
    assert calls[2][2]["fields"] == "id,username"
    with TestingSession() as db:
        connection = db.scalar(select(SocialConnection))
        assert connection.instagram_id == "881" and connection.instagram_client_business_id == "business-66"
        assert connection.instagram_token_expires_at is None
    status = client.get("/api/v1/social/connections").json()
    assert status["instagram_token_expiry_status"] == "unknown"
    assert "expiry metadata" in status["instagram"]["message"]


def test_instagram_callback_logs_safe_failure_stage_and_connections_status(monkeypatch, caplog):
    caplog.set_level("INFO")
    client.post("/api/v1/restaurants", json={"name": "Instagram Diagnostic Kitchen"})
    for key, value in {
        "META_APP_ID": "diagnostic-app",
        "META_APP_SECRET": "diagnostic-secret-never-log",
        "META_INSTAGRAM_UNIFIED_CONFIG_ID": "selected-config",
        "META_INSTAGRAM_REDIRECT_URL": "http://localhost:8000/api/v1/social/instagram/callback",
        "META_GRAPH_API_VERSION": "v27.0",
        "META_TOKEN_ENCRYPTION_KEY": "diagnostic-encryption-never-log",
    }.items():
        monkeypatch.setenv(key, value)
    from urllib.parse import parse_qs, urlsplit
    auth = client.get("/api/v1/social/instagram/connect").json()["authorization_url"]
    state = parse_qs(urlsplit(auth).query)["state"][0]
    unified_token = "unified-user-token-never-log"

    def fail_account_lookup(method, path, *, params=None, data=None, timeout=25):
        if path == "oauth/access_token":
            return {"access_token": unified_token}
        if path == "me":
            return {"id": "system-user", "client_business_id": "client-business"}
        assert path == "me/assigned_instagram_accounts"
        raise RuntimeError(f"provider included {unified_token} and diagnostic-secret-never-log")

    monkeypatch.setattr(social_api, "meta_request", fail_account_lookup)
    callback = client.get("/api/v1/social/instagram/callback", params={
        "state": state, "code": "authorization-code-never-log",
    }, follow_redirects=False)
    assert callback.status_code == 307 and "meta_error=connection_failed" in callback.headers["location"]
    social_events = "\n".join(record.getMessage() for record in caplog.records if record.name == "app.api.social")
    assert "stage=account_lookup" in social_events
    for secret in (state, "authorization-code-never-log", unified_token, "diagnostic-secret-never-log", "diagnostic-encryption-never-log"):
        assert secret not in social_events

    caplog.clear()
    status = client.get("/api/v1/social/connections")
    assert status.status_code == 200 and status.json()["instagram"]["connected"] is False
    assert "social_connections_status instagram_connected=False" in "\n".join(
        record.getMessage() for record in caplog.records if record.name == "app.api.social"
    )


def test_expired_instagram_token_requires_reconnection(monkeypatch):
    for key, value in {"META_APP_ID": "test-app", "META_APP_SECRET": "test-app-secret",
        "META_INSTAGRAM_REDIRECT_URL": "http://localhost:8000/api/v1/social/instagram/callback",
        "META_GRAPH_API_VERSION": "v27.0", "META_TOKEN_ENCRYPTION_KEY": "test-encryption-key"}.items():
        monkeypatch.setenv(key, value)
    restaurant = client.post("/api/v1/restaurants", json={"name": "Expired Instagram Kitchen"}).json()
    with TestingSession() as db:
        owner_id = db.scalar(select(Restaurant.owner_user_id).where(Restaurant.id == restaurant["id"]))
        db.add(SocialConnection(owner_user_id=owner_id, instagram_id="ig-expired", instagram_username="expired_kitchen",
            instagram_token=social_api.encrypt_token("expired-token"),
            instagram_token_expires_at=datetime.now(timezone.utc) - timedelta(minutes=1)))
        db.commit()
    post = client.post("/api/v1/social/posts", json={"restaurant_id": restaurant["id"], "platform": "instagram",
        "caption": "Dinner", "image_url": "https://cdn.example.test/dinner.jpg"}).json()
    client.post(f"/api/v1/social/posts/{post['id']}/approve")
    response = client.post(f"/api/v1/social/posts/{post['id']}/publish")
    assert response.status_code == 502
    assert "expired" in response.json()["detail"]
    assert client.get("/api/v1/social/connections").json()["instagram_token_expiry_status"] == "expired"


def test_scheduled_publisher_logs_safe_diagnostic_for_invalid_schedule(monkeypatch, caplog):
    restaurant = client.post("/api/v1/restaurants", json={"name": "Scheduler Diagnostic Kitchen"}).json()
    with TestingSession() as db:
        owner_id = db.scalar(select(Restaurant.owner_user_id).where(Restaurant.id == restaurant["id"]))
        post = SocialPost(restaurant_id=restaurant["id"], owner_user_id=owner_id,
            platform="instagram", caption="private caption", scheduled_at="provider-secret-never-log",
            status="scheduled")
        db.add(post)
        db.commit()
        post_id = post.id

    monkeypatch.setattr(social_api, "SessionLocal", TestingSession)
    social_api.publish_due_posts()

    message = "\n".join(record.getMessage() for record in caplog.records if record.name == "app.api.social")
    assert f"post_id={post_id}" in message
    assert "exception_type=ValueError" in message
    assert "provider-secret-never-log" not in message
    assert "private caption" not in message


def test_meta_oauth_state_is_single_use_expiring_and_purpose_bound():
    restaurant = client.post("/api/v1/restaurants", json={"name": "OAuth State Kitchen"}).json()
    with TestingSession() as db:
        owner_id = db.scalar(select(Restaurant.owner_user_id).where(Restaurant.id == restaurant["id"]))
        state = social_api.create_oauth_state(db, owner_id, "facebook")
        with pytest.raises(HTTPException):
            social_api.verify_state(state, db, "instagram_business")
        assert social_api.verify_state(state, db, "facebook") == owner_id
        with pytest.raises(HTTPException):
            social_api.verify_state(state, db, "facebook")

        expired = social_api.create_oauth_state(db, owner_id, "instagram_business")
        encoded_expired = expired.split(".")[0]
        nonce = json.loads(base64.urlsafe_b64decode(encoded_expired + "=" * (-len(encoded_expired) % 4)))["nonce"]
        row = db.get(MetaOAuthState, hashlib.sha256(nonce.encode()).hexdigest())
        row.expires_at = datetime.now(timezone.utc) - timedelta(seconds=1)
        db.commit()
        with pytest.raises(HTTPException):
            social_api.verify_state(expired, db, "instagram_business")

        rebound = social_api.create_oauth_state(db, owner_id, "facebook")
        encoded_rebound = rebound.split(".")[0]
        rebound_nonce = json.loads(base64.urlsafe_b64decode(encoded_rebound + "=" * (-len(encoded_rebound) % 4)))["nonce"]
        rebound_row = db.get(MetaOAuthState, hashlib.sha256(rebound_nonce.encode()).hexdigest())
        other_user = User(email="other-state-user@example.com", password_hash=hash_password("other-state-password-123"))
        db.add(other_user)
        db.flush()
        rebound_row.user_id = other_user.id
        db.commit()
        with pytest.raises(HTTPException):
            social_api.verify_state(rebound, db, "facebook")


def test_meta_oauth_callbacks_use_fixed_errors_and_connection_permissions(monkeypatch):
    for key, value in {"META_APP_ID": "test-app", "META_APP_SECRET": "private-test-secret",
        "META_REDIRECT_URL": "http://localhost:8000/api/v1/social/meta/callback", "META_GRAPH_API_VERSION": "v27.0",
        "META_TOKEN_ENCRYPTION_KEY": "test-encryption-key"}.items():
        monkeypatch.setenv(key, value)
    restaurant = client.post("/api/v1/restaurants", json={"name": "OAuth Callback Kitchen"}).json()
    auth = client.get("/api/v1/social/meta/connect").json()["authorization_url"]
    from urllib.parse import parse_qs, urlsplit
    state = parse_qs(urlsplit(auth).query)["state"][0]

    def failed_meta(*_args, **_kwargs):
        raise RuntimeError("provider failure contains private-test-secret and raw-provider-details")
    monkeypatch.setattr(social_api, "meta_request", failed_meta)
    callback = client.get("/api/v1/social/meta/callback", params={"state": state, "code": "temporary-code"}, follow_redirects=False)
    assert callback.status_code == 307
    assert "meta_error=connection_failed" in callback.headers["location"]
    assert "private-test-secret" not in callback.headers["location"]
    assert "raw-provider-details" not in callback.headers["location"]
    replay = client.get("/api/v1/social/meta/callback", params={"state": state, "code": "temporary-code"}, follow_redirects=False)
    assert "meta_error=invalid_state" in replay.headers["location"]

    denied = TestClient(app, headers={"Origin": "http://localhost:3000"})
    assert denied.post("/api/v1/auth/register", json={"email": "no-social@example.com", "password": "another-test-password-123"}).status_code == 201
    assert denied.get("/api/v1/social/meta/connect").status_code == 403
    assert denied.delete("/api/v1/social/meta/connect").status_code == 403
    assert denied.delete("/api/v1/social/instagram/connect").status_code == 403


def test_facebook_page_token_expiry_blocks_publish(monkeypatch):
    for key, value in {"META_APP_ID": "test-app", "META_APP_SECRET": "test-app-secret",
        "META_REDIRECT_URL": "http://localhost:8000/api/v1/social/meta/callback", "META_GRAPH_API_VERSION": "v27.0",
        "META_TOKEN_ENCRYPTION_KEY": "test-encryption-key"}.items():
        monkeypatch.setenv(key, value)
    restaurant = client.post("/api/v1/restaurants", json={"name": "Expired Page Token Kitchen"}).json()
    with TestingSession() as db:
        owner_id = db.scalar(select(Restaurant.owner_user_id).where(Restaurant.id == restaurant["id"]))
        db.add(SocialConnection(owner_user_id=owner_id, page_id="page-expired", page_name="Expired",
            page_token=social_api.encrypt_token("expired-page-token"),
            page_token_expires_at=datetime.now(timezone.utc) - timedelta(seconds=1)))
        db.commit()
    post = client.post("/api/v1/social/posts", json={"restaurant_id": restaurant["id"], "platform": "facebook",
        "caption": "Dinner", "image_url": "https://cdn.example.test/dinner.jpg"}).json()
    client.post(f"/api/v1/social/posts/{post['id']}/approve")
    response = client.post(f"/api/v1/social/posts/{post['id']}/publish")
    assert response.status_code == 502 and "expired" in response.json()["detail"]
    assert client.get("/api/v1/social/connections").json()["facebook_token_expiry_status"] == "expired"


def test_facebook_oauth_persists_encrypted_expiry_metadata(monkeypatch):
    for key, value in {"META_APP_ID": "test-app", "META_APP_SECRET": "private-test-secret",
        "META_REDIRECT_URL": "http://localhost:8000/api/v1/social/meta/callback", "META_GRAPH_API_VERSION": "v27.0",
        "META_TOKEN_ENCRYPTION_KEY": "test-encryption-key"}.items():
        monkeypatch.setenv(key, value)
    restaurant = client.post("/api/v1/restaurants", json={"name": "Facebook Expiry Kitchen"}).json()
    auth = client.get("/api/v1/social/meta/connect").json()["authorization_url"]
    from urllib.parse import parse_qs, urlsplit
    state = parse_qs(urlsplit(auth).query)["state"][0]
    calls = []

    def fake_meta(method, path, *, params=None, data=None, timeout=25):
        calls.append(path)
        if params.get("grant_type") == "fb_exchange_token":
            return {"access_token": "long-lived-user-token", "expires_in": 5000}
        if path == "oauth/access_token":
            return {"access_token": "short-lived-user-token", "expires_in": 3600}
        raise AssertionError(f"Unexpected Meta request: {path}")
    monkeypatch.setattr(social_api, "meta_request", fake_meta)
    callback = client.get("/api/v1/social/meta/callback", params={"state": state, "code": "temporary-code"}, follow_redirects=False)
    assert callback.status_code == 307 and "meta_connected=1" in callback.headers["location"]
    assert "long-lived-user-token" not in callback.headers["location"]
    assert calls == ["oauth/access_token", "oauth/access_token"]
    with TestingSession() as db:
        connection = db.scalar(select(SocialConnection))
        assert connection.user_token != "long-lived-user-token"
        assert social_api.decrypt_token(connection.user_token) == "long-lived-user-token"
        assert connection.user_token_expires_at is not None
        assert connection.user_token_expires_at.replace(tzinfo=timezone.utc) > datetime.now(timezone.utc)
    assert client.get("/api/v1/social/connections").json()["facebook_token_expiry_status"] == "known"


def test_meta_publish_approval_and_failure_history(monkeypatch):
    monkeypatch.setenv("META_APP_ID", "test-app")
    monkeypatch.setenv("META_APP_SECRET", "test-app-secret")
    monkeypatch.setenv("META_REDIRECT_URL", "http://localhost:8000/api/v1/social/meta/callback")
    monkeypatch.setenv("META_GRAPH_API_VERSION", "v22.0")
    monkeypatch.setenv("META_TOKEN_ENCRYPTION_KEY", "test-encryption-key")
    restaurant = client.post("/api/v1/restaurants", json={"name": "Publisher Kitchen"}).json()
    with TestingSession() as db:
        owner_id = db.scalar(select(Restaurant.owner_user_id).where(Restaurant.id == restaurant["id"]))
        db.add(SocialConnection(owner_user_id=owner_id, page_id="page-42", page_name="Page 42",
                                page_token=social_api.encrypt_token("private-page-token")))
        db.commit()
    draft = client.post("/api/v1/social/posts", json={"restaurant_id": restaurant["id"], "platform": "facebook",
        "caption": "Fresh pasta", "image_url": "https://cdn.example.test/pasta.jpg"}).json()
    assert client.post(f"/api/v1/social/posts/{draft['id']}/publish").status_code == 502
    assert client.post(f"/api/v1/social/posts/{draft['id']}/approve").status_code == 200
    calls = []
    def fake_meta(method, path, *, params=None, data=None, timeout=25):
        calls.append((method, path, data))
        assert "private-page-token" in (data or {}).values()
        return {"post_id": "page_42_123"}
    monkeypatch.setattr(social_api, "meta_request", fake_meta)
    published = client.post(f"/api/v1/social/posts/{draft['id']}/publish")
    assert published.status_code == 200
    assert published.json()["status"] == "published" and published.json()["platform_post_id"] == "page_42_123"
    assert published.json()["published_at"] and "private-page-token" not in published.text
    assert calls[0][1] == "page-42/photos"

    other = client.post("/api/v1/social/posts", json={"restaurant_id": restaurant["id"], "platform": "facebook",
        "caption": "Dinner", "image_url": "https://cdn.example.test/dinner.jpg"}).json()
    client.post(f"/api/v1/social/posts/{other['id']}/approve")
    monkeypatch.setattr(social_api, "meta_request", lambda *a, **k: (_ for _ in ()).throw(RuntimeError("Meta permission denied")))
    failed = client.post(f"/api/v1/social/posts/{other['id']}/publish")
    assert failed.status_code == 502
    assert failed.json()["detail"] == "Meta permission denied"
    history = client.get("/api/v1/social/posts").json()
    error_post = next(item for item in history if item["id"] == other["id"])
    assert error_post["status"] == "failed" and error_post["api_error"] == "Meta permission denied"


def test_meta_instagram_image_container_publish(monkeypatch):
    for key, value in {"META_APP_ID": "test-app", "META_APP_SECRET": "test-app-secret",
        "META_REDIRECT_URL": "http://localhost:8000/api/v1/social/meta/callback", "META_GRAPH_API_VERSION": "v22.0",
        "META_TOKEN_ENCRYPTION_KEY": "test-encryption-key"}.items():
        monkeypatch.setenv(key, value)
    monkeypatch.setattr(social_api.time, "sleep", lambda _seconds: None)
    restaurant = client.post("/api/v1/restaurants", json={"name": "Instagram Kitchen"}).json()
    with TestingSession() as db:
        owner_id = db.scalar(select(Restaurant.owner_user_id).where(Restaurant.id == restaurant["id"]))
        db.add(SocialConnection(owner_user_id=owner_id, page_id="page-ig", page_name="IG Page",
            page_token=social_api.encrypt_token("page-token"), instagram_id="ig-account", instagram_username="ig_kitchen"))
        db.commit()
    post = client.post("/api/v1/social/posts", json={"restaurant_id": restaurant["id"], "platform": "instagram",
        "caption": "Lunch special", "image_url": "https://cdn.example.test/lunch.jpg"}).json()
    client.post(f"/api/v1/social/posts/{post['id']}/approve")
    calls = []
    def fake_meta(method, path, *, params=None, data=None, timeout=25):
        calls.append((method, path))
        if path == "ig-account/media": return {"id": "container-123"}
        if path == "container-123": return {"status_code": "FINISHED"}
        if path == "ig-account/media_publish": return {"id": "ig-post-456"}
        raise AssertionError(f"Unexpected Graph API request: {method} {path}")
    monkeypatch.setattr(social_api, "meta_request", fake_meta)
    result = client.post(f"/api/v1/social/posts/{post['id']}/publish")
    assert result.status_code == 200
    assert result.json()["platform_post_id"] == "ig-post-456"
    assert calls == [("POST", "ig-account/media"), ("GET", "container-123"), ("POST", "ig-account/media_publish")]


def test_instagram_generated_image_publishes_through_signed_public_jpeg(monkeypatch, tmp_path):
    from io import BytesIO
    from PIL import Image

    monkeypatch.setenv("BACKEND_PUBLIC_URL", "https://api.example.test")
    monkeypatch.setenv("META_APP_ID", "test-app")
    monkeypatch.setenv("META_APP_SECRET", "test-app-secret")
    monkeypatch.setenv("META_REDIRECT_URL", "http://localhost:8000/api/v1/social/meta/callback")
    monkeypatch.setenv("META_GRAPH_API_VERSION", "v27.0")
    monkeypatch.setenv("META_TOKEN_ENCRYPTION_KEY", "test-encryption-key")
    monkeypatch.setattr(social_api, "GENERATED_IMAGE_DIR", tmp_path)
    restaurant = client.post("/api/v1/restaurants", json={"name": "Generated Instagram Kitchen"}).json()
    image_id = "c" * 32
    png = BytesIO()
    Image.new("RGBA", (4, 3), (120, 80, 40, 128)).save(png, format="PNG")
    (tmp_path / f"{image_id}.png").write_bytes(png.getvalue())
    with TestingSession() as db:
        owner_id = db.scalar(select(Restaurant.owner_user_id).where(Restaurant.id == restaurant["id"]))
        db.add(GeneratedImage(id=image_id, restaurant_id=restaurant["id"], owner_user_id=owner_id,
            file_name=f"{image_id}.png", media_type="image/png", prompt="food", style="minimalist", aspect_ratio="1:1"))
        db.add(SocialConnection(owner_user_id=owner_id, instagram_token=social_api.encrypt_token("ig-token"),
            instagram_id="ig-account", instagram_username="ig_kitchen"))
        db.commit()
    draft = client.post("/api/v1/social/posts", json={"restaurant_id": restaurant["id"], "platform": "instagram",
        "caption": "Seasonal dish", "image_url": f"/api/v1/social/images/{image_id}"}).json()
    client.post(f"/api/v1/social/posts/{draft['id']}/approve")
    requests = []

    def fake_meta(method, path, *, params=None, data=None, timeout=25):
        requests.append((method, path, params, data))
        if path == "ig-account/media":
            assert data["image_url"].startswith("https://api.example.test/api/v1/social/publish-images/")
            return {"id": "container-signed"}
        if path == "container-signed":
            return {"status_code": "FINISHED"}
        if path == "ig-account/media_publish":
            return {"id": "published-signed"}
        raise AssertionError(f"Unexpected Meta request: {path}")

    monkeypatch.setattr(social_api, "meta_request", fake_meta)
    result = client.post(f"/api/v1/social/posts/{draft['id']}/publish")
    assert result.status_code == 200 and result.json()["status"] == "published"
    published_url = requests[0][3]["image_url"]
    fetched = client.get(published_url.removeprefix("https://api.example.test"))
    assert fetched.status_code == 200 and fetched.headers["content-type"] == "image/jpeg"
    with Image.open(BytesIO(fetched.content)) as converted:
        assert converted.format == "JPEG" and converted.mode == "RGB"
    assert client.get(published_url.removeprefix("https://api.example.test").replace("signature=", "signature=bad", 1)).status_code == 404


def test_instagram_rejects_non_jpeg_image_with_actionable_error(monkeypatch):
    monkeypatch.setenv("META_APP_ID", "test-app")
    monkeypatch.setenv("META_APP_SECRET", "test-app-secret")
    monkeypatch.setenv("META_REDIRECT_URL", "http://localhost:8000/api/v1/social/meta/callback")
    monkeypatch.setenv("META_GRAPH_API_VERSION", "v27.0")
    monkeypatch.setenv("META_TOKEN_ENCRYPTION_KEY", "test-encryption-key")
    restaurant = client.post("/api/v1/restaurants", json={"name": "PNG Instagram Kitchen"}).json()
    with TestingSession() as db:
        owner_id = db.scalar(select(Restaurant.owner_user_id).where(Restaurant.id == restaurant["id"]))
        db.add(SocialConnection(owner_user_id=owner_id, instagram_token=social_api.encrypt_token("ig-token"), instagram_id="ig-account"))
        db.commit()
    draft = client.post("/api/v1/social/posts", json={"restaurant_id": restaurant["id"], "platform": "instagram",
        "caption": "Seasonal dish", "image_url": "https://cdn.example.test/dish.png"}).json()
    client.post(f"/api/v1/social/posts/{draft['id']}/approve")
    response = client.post(f"/api/v1/social/posts/{draft['id']}/publish")
    assert response.status_code == 502 and "JPEG files only" in response.json()["detail"]


def test_campaign_approval_requires_completed_qa_and_is_scoped():
    restaurant = client.post("/api/v1/restaurants", json={"name": "Review Kitchen"}).json()
    campaign = client.post("/api/v1/campaigns", json={
        "restaurant_id": restaurant["id"], "name": "Review campaign", "objective": "Increase local weekday visits",
        "target_audience": "Nearby diners", "budget": 500, "start_date": "2026-06-01", "end_date": "2026-06-30",
    }).json()
    assert campaign["status"] == "completed"
    assert campaign["qa_feedback"]["approved"] is True
    decided = client.post(f"/api/v1/approvals/campaigns/{campaign['id']}", json={"decision": "approved", "reviewer": "forged@example.com", "notes": "Reviewed"})
    assert decided.status_code == 201
    assert decided.json()["decision"] == "approved"
    assert decided.json()["reviewer"] == "suite@example.com"
    assert client.get(f"/api/v1/campaigns/{campaign['id']}").json()["approval_status"] == "approved"
    assert client.get("/api/v1/approvals").json()[0]["campaign_id"] == campaign["id"]
    summary = client.get("/api/v1/dashboard/summary").json()
    assert summary["awaiting_approval"] == 0
    assert summary["approval_rate"] == 100.0

    client.post("/api/v1/auth/logout")
    assert client.post("/api/v1/auth/register", json={"email": "other-reviewer@example.com", "password": "another-long-test-password"}).status_code == 201
    assert client.get("/api/v1/approvals").json() == []
    assert client.post(f"/api/v1/approvals/campaigns/{campaign['id']}", json={"decision": "rejected"}).status_code == 404


def test_async_campaign_execution_returns_persisted_run_and_completes():
    restaurant = client.post("/api/v1/restaurants", json={"name": "Async Kitchen"}).json()
    response = client.post("/api/v1/campaigns/async", json={
        "restaurant_id": restaurant["id"], "name": "Async campaign", "objective": "Prepare a campaign without blocking the browser",
        "target_audience": "Nearby diners", "budget": 500, "start_date": "2026-06-01", "end_date": "2026-06-30",
    })
    assert response.status_code == 202
    initial = response.json()
    assert initial["status"] == "running"
    saved = client.get(f"/api/v1/campaigns/{initial['id']}").json()
    assert saved["status"] == "completed"
    assert len(saved["workflow_progress"]) >= 8


def test_approval_cannot_bypass_failed_quality_review():
    restaurant = client.post("/api/v1/restaurants", json={"name": "QA Gate Kitchen"}).json()
    campaign = client.post("/api/v1/campaigns", json={
        "restaurant_id": restaurant["id"], "name": "QA gate campaign", "objective": "Protect the human review process",
        "target_audience": "Nearby diners", "budget": 500, "start_date": "2026-06-01", "end_date": "2026-06-30",
    }).json()
    with TestingSession() as db:
        saved = db.get(Campaign, campaign["id"])
        saved.status = "needs_revision"
        saved.qa_feedback = {"approved": False}
        db.commit()
    approved = client.post(f"/api/v1/approvals/campaigns/{campaign['id']}", json={"decision": "approved"})
    assert approved.status_code == 409
    rejected = client.post(f"/api/v1/approvals/campaigns/{campaign['id']}", json={"decision": "rejected", "notes": "QA failed"})
    assert rejected.status_code == 201


def test_qa_revision_can_be_retried_without_repeating_specialist_work():
    restaurant = client.post("/api/v1/restaurants", json={"name": "Revision Kitchen"}).json()
    campaign = client.post("/api/v1/campaigns", json={
        "restaurant_id": restaurant["id"], "name": "Revision campaign", "objective": "Refresh the final quality review",
        "target_audience": "Nearby diners", "budget": 500, "start_date": "2026-06-01", "end_date": "2026-06-30",
    }).json()
    with TestingSession() as db:
        saved = db.get(Campaign, campaign["id"])
        saved.status = "needs_revision"
        saved.agent_outputs = {**saved.agent_outputs, "Quality Assurance": {**saved.agent_outputs["Quality Assurance"], "approved": False}}
        saved.qa_feedback = {"approved": False, "feedback": "Please recheck."}
        db.commit()
    response = client.post(f"/api/v1/campaigns/{campaign['id']}/retry/async")
    assert response.status_code == 202
    refreshed = client.get(f"/api/v1/campaigns/{campaign['id']}").json()
    assert refreshed["status"] == "completed"
    assert refreshed["qa_feedback"]["approved"] is True


def test_campaign_exports_are_authenticated_scoped_and_email_is_draft_only():
    restaurant = client.post("/api/v1/restaurants", json={"name": "Export Kitchen"}).json()
    campaign = client.post("/api/v1/campaigns", json={
        "restaurant_id": restaurant["id"], "name": "Export campaign", "objective": "Prepare a reusable seasonal campaign",
        "target_audience": "Nearby diners", "budget": 500, "start_date": "2026-06-01", "end_date": "2026-06-30",
    }).json()
    csv_response = client.get(f"/api/v1/approvals/campaigns/{campaign['id']}/export.csv")
    assert csv_response.status_code == 200
    assert "text/csv" in csv_response.headers["content-type"]
    assert "Project Manager" in csv_response.text
    draft = client.get(f"/api/v1/approvals/campaigns/{campaign['id']}/email-draft.eml")
    assert draft.status_code == 200
    assert "DRAFT - NOT SENT" in draft.text
    client.post("/api/v1/auth/logout")
    assert client.post("/api/v1/auth/register", json={"email": "export-other@example.com", "password": "another-long-test-password"}).status_code == 201
    assert client.get(f"/api/v1/approvals/campaigns/{campaign['id']}/export.csv").status_code == 404
    assert client.get(f"/api/v1/approvals/campaigns/{campaign['id']}/email-draft.eml").status_code == 404


def test_csv_export_neutralizes_spreadsheet_formulas():
    restaurant = client.post("/api/v1/restaurants", json={"name": "Formula Kitchen"}).json()
    response = client.post("/api/v1/campaigns", json={
        "restaurant_id": restaurant["id"], "name": "=HYPERLINK(\"https://example.invalid\")", "objective": "Prevent spreadsheet formulas from executing",
        "target_audience": "Nearby diners", "budget": 500, "start_date": "2026-06-01", "end_date": "2026-06-30",
    })
    assert response.status_code == 201
    exported = client.get(f"/api/v1/approvals/campaigns/{response.json()['id']}/export.csv")
    assert "'=HYPERLINK" in exported.text

def test_auth_registration_hashes_password_and_creates_session():
    response = client.post("/api/v1/auth/register", json={"email": "  TEST@example.com ", "password": "a-long-test-password"})
    assert response.status_code == 201
    assert response.json()["email"] == "test@example.com"
    assert "password" not in response.json() and "password_hash" not in response.json()
    assert "restaurantai_session=" in response.headers["set-cookie"]
    assert "httponly" in response.headers["set-cookie"].lower()
    assert "samesite=lax" in response.headers["set-cookie"].lower()
    assert "path=/" in response.headers["set-cookie"].lower()
    assert "max-age=1209600" in response.headers["set-cookie"].lower()
    assert "secure" not in response.headers["set-cookie"].lower()
    session_token = client.cookies.get(SESSION_COOKIE)
    assert session_token
    with TestingSession() as db:
        user = db.scalar(select(User).where(User.email == "test@example.com"))
        assert user is not None
        assert user.password_hash.startswith("scrypt$")
        assert user.password_hash.split("$")[3] == "5"
        assert user.password_hash != "a-long-test-password"
        stored_session = db.query(UserSession).filter_by(user_id=user.id).one()
        assert stored_session.token_hash == hashlib.sha256(session_token.encode("ascii")).hexdigest()
        assert stored_session.token_hash != session_token
    assert client.get("/api/v1/auth/me").json()["id"] == response.json()["id"]


def test_auth_jwt_bearer_validation_and_revocation():
    from app.auth import create_access_token, decode_access_token

    registered = client.post("/api/v1/auth/register", json={"email": "bearer@example.com", "password": "a-long-test-password"})
    assert registered.status_code == 201
    body = registered.json()
    token = body["access_token"]
    assert body["token_type"] == "bearer"
    assert len(token.split(".")) == 3
    assert decode_access_token(token)["sub"] == str(body["id"])

    bearer_client = TestClient(app, headers={"Origin": "http://localhost:3000", "Authorization": f"Bearer {token}"})
    assert bearer_client.get("/api/v1/auth/me").json()["id"] == body["id"]
    assert bearer_client.get("/api/v1/restaurants").status_code == 200
    tampered = token[:-1] + ("a" if token[-1] != "a" else "b")
    invalid_client = TestClient(app, headers={"Authorization": f"Bearer {tampered}"})
    assert invalid_client.get("/api/v1/auth/me").status_code == 401

    revoked = bearer_client.post("/api/v1/auth/logout")
    assert revoked.status_code == 204
    assert bearer_client.get("/api/v1/auth/me").status_code == 401
    expired = create_access_token(body["id"], now=datetime.now(timezone.utc) - timedelta(days=15))
    assert decode_access_token(expired) is None


def test_password_change_requires_current_secret_and_revokes_other_sessions():
    with TestingSession() as db:
        user = db.scalar(select(User).where(User.email == "suite@example.com"))
        user_id = user.id
        db.add(UserSession(token_hash="a" * 64, user_id=user_id, expires_at=datetime.now(timezone.utc) + timedelta(days=2)))
        db.commit()
    invalid = client.post("/api/v1/auth/password", json={"current_password": "incorrect-password", "new_password": "replacement-password-123"})
    assert invalid.status_code == 400
    changed = client.post("/api/v1/auth/password", json={"current_password": "suite-test-password-123", "new_password": "replacement-password-123"})
    assert changed.status_code == 204
    assert client.get("/api/v1/auth/me").status_code == 200
    with TestingSession() as db:
        assert db.query(UserSession).filter(UserSession.user_id == user_id).count() == 1
    client.post("/api/v1/auth/logout")
    old_login = client.post("/api/v1/auth/login", json={"email": "suite@example.com", "password": "suite-test-password-123"})
    new_login = client.post("/api/v1/auth/login", json={"email": "suite@example.com", "password": "replacement-password-123"})
    assert old_login.status_code == 401
    assert new_login.status_code == 200
def test_auth_registration_rejects_duplicate_email_and_weak_password():
    payload = {"email": "person@example.com", "password": "a-long-test-password"}
    assert client.post("/api/v1/auth/register", json=payload).status_code == 201
    assert client.post("/api/v1/auth/register", json={**payload, "email": "PERSON@example.com"}).status_code == 409
    assert client.post("/api/v1/auth/register", json={"email": "person2@example.com", "password": "short"}).status_code == 422

def test_auth_login_sets_session_and_invalid_credentials_are_rejected():
    password = "another-long-test-password"
    assert client.post("/api/v1/auth/register", json={"email": "login@example.com", "password": password}).status_code == 201
    client.post("/api/v1/auth/logout")
    response = client.post("/api/v1/auth/login", json={"email": "LOGIN@example.com", "password": password})
    assert response.status_code == 200
    assert response.json()["email"] == "login@example.com"
    assert "restaurantai_session=" in response.headers["set-cookie"]
    assert client.post("/api/v1/auth/login", json={"email": "login@example.com", "password": "wrong-long-password"}).status_code == 401
    assert client.post("/api/v1/auth/login", json={"email": "missing@example.com", "password": password}).status_code == 401

def test_auth_current_user_is_protected_and_logout_revokes_session():
    assert client.get("/api/v1/auth/me").status_code == 401
    registered = client.post("/api/v1/auth/register", json={"email": "logout@example.com", "password": "another-long-test-password"})
    assert client.get("/api/v1/auth/me").status_code == 200
    assert client.post("/api/v1/auth/logout").status_code == 204
    assert client.get("/api/v1/auth/me").status_code == 401
    with TestingSession() as db:
        assert db.query(UserSession).filter_by(user_id=registered.json()["id"]).count() == 0

def test_auth_expired_session_is_rejected_and_cleaned_up(monkeypatch):
    response = client.post("/api/v1/auth/register", json={"email": "expired@example.com", "password": "another-long-test-password"})
    assert response.status_code == 201
    with TestingSession() as db:
        session = db.query(UserSession).filter_by(user_id=response.json()["id"]).one()
        session.expires_at = datetime.now(timezone.utc) - timedelta(seconds=1)
        db.add(UserSession(token_hash="f" * 64, user_id=response.json()["id"], expires_at=datetime.now(timezone.utc) - timedelta(seconds=2)))
        db.commit()
    import app.auth as auth_module
    monkeypatch.setattr(auth_module, "_last_session_cleanup", 0.0)
    assert client.get("/api/v1/auth/me").status_code == 401
    with TestingSession() as db:
        assert db.query(UserSession).filter_by(user_id=response.json()["id"]).count() == 0

def test_auth_invalid_cookie_logout_clears_cookie():
    client.cookies.set(SESSION_COOKIE, "not-a-valid-session-token")
    response = client.post("/api/v1/auth/logout")
    assert response.status_code == 204
    assert "max-age=0" in response.headers["set-cookie"].lower()
    assert f"{SESSION_COOKIE}=" in response.headers["set-cookie"]

def test_auth_production_cookie_is_secure_and_invalid_config_fails(monkeypatch):
    monkeypatch.setenv("APP_ENV", "production")
    monkeypatch.delenv("AUTH_COOKIE_SECURE", raising=False)
    monkeypatch.setenv("JWT_SECRET_KEY", "test-production-secret-that-is-long-enough-32")
    assert cookie_settings() == {"secure": True, "samesite": "lax"}
    db = TestingSession()
    db.add(User(email="secure@example.com", password_hash=hash_password("another-long-test-password"), email_verified=True))
    db.commit(); db.close()
    response = client.post("/api/v1/auth/login", json={"email": "secure@example.com", "password": "another-long-test-password"})
    assert response.status_code == 200
    assert "secure" in response.headers["set-cookie"].lower()
    monkeypatch.setenv("AUTH_COOKIE_SECURE", "false")
    with pytest.raises(RuntimeError, match="must be enabled"):
        cookie_settings()
    monkeypatch.delenv("AUTH_COOKIE_SECURE", raising=False)
    monkeypatch.delenv("JWT_SECRET_KEY", raising=False)
    from app.auth import jwt_secret
    with pytest.raises(RuntimeError, match="JWT_SECRET_KEY must be configured"):
        jwt_secret()
    monkeypatch.setenv("JWT_SECRET_KEY", "replace-with-a-random-secret-at-least-32-characters-long")
    with pytest.raises(RuntimeError, match="Replace the development/example"):
        jwt_secret()

def test_auth_rate_limits_registration_and_login(monkeypatch):
    for index in range(5):
        response = client.post("/api/v1/auth/register", json={"email": f"limited{index}@example.com", "password": "another-long-test-password"})
        assert response.status_code == 201
    blocked_registration = client.post("/api/v1/auth/register", json={"email": "limited6@example.com", "password": "another-long-test-password"})
    assert blocked_registration.status_code == 429
    assert "retry-after" in blocked_registration.headers

    auth_rate_limiter.clear()
    with TestingSession() as db:
        db.add(User(email="rate-login@example.com", password_hash=hash_password("another-long-test-password")))
        db.commit()
    monkeypatch.setattr("app.api.auth.verify_password", lambda password, encoded: False)
    for _ in range(10):
        assert client.post("/api/v1/auth/login", json={"email": "rate-login@example.com", "password": "another-long-test-password"}).status_code == 401
    assert client.post("/api/v1/auth/login", json={"email": "rate-login@example.com", "password": "another-long-test-password"}).status_code == 429

def test_auth_rejects_untrusted_origin_and_missing_origin_for_auth_entrypoints():
    payload = {"email": "csrf@example.com", "password": "another-long-test-password"}
    assert client.post("/api/v1/auth/register", json=payload, headers={"Origin": "https://attacker.example"}).status_code == 403
    without_origin = TestClient(app)
    assert without_origin.post("/api/v1/auth/register", json=payload).status_code == 403
    assert without_origin.post("/api/v1/auth/register", json=payload, headers={"Referer": "http://localhost:3000/register"}).status_code == 201

def test_auth_csrf_origin_guard_and_credentialed_cors():
    registered = client.post("/api/v1/auth/register", json={"email": "origin@example.com", "password": "another-long-test-password"})
    assert registered.status_code == 201
    protected_write = {"name": "Origin Kitchen"}
    denied = client.post("/api/v1/restaurants", json=protected_write, headers={"Origin": "https://attacker.example"})
    assert denied.status_code == 403
    without_origin = TestClient(app)
    without_origin.cookies.update(client.cookies)
    assert without_origin.post("/api/v1/restaurants", json=protected_write).status_code == 403
    allowed = client.post("/api/v1/restaurants", json=protected_write, headers={"Origin": "http://localhost:3000"})
    assert allowed.status_code == 201
    allowed_loopback = client.post("/api/v1/restaurants", json={"name": "Loopback Origin Kitchen"}, headers={"Origin": "http://127.0.0.1:3000"})
    assert allowed_loopback.status_code == 201
    rejected = client.post("/api/v1/restaurants", json={"name": "Rejected Origin Kitchen"}, headers={"Origin": "https://attacker.example"})
    assert rejected.status_code == 403
    preflight = client.options("/api/v1/restaurants", headers={
        "Origin": "http://localhost:3000",
        "Access-Control-Request-Method": "POST",
        "Access-Control-Request-Headers": "content-type,authorization",
    })
    assert preflight.status_code == 200
    assert preflight.headers["access-control-allow-origin"] == "http://localhost:3000"
    loopback_preflight = client.options("/api/v1/restaurants", headers={
        "Origin": "http://127.0.0.1:3000",
        "Access-Control-Request-Method": "POST",
        "Access-Control-Request-Headers": "content-type,authorization",
    })
    assert loopback_preflight.status_code == 200
    assert loopback_preflight.headers["access-control-allow-origin"] == "http://127.0.0.1:3000"
    assert preflight.headers["access-control-allow-credentials"] == "true"
    assert "POST" in preflight.headers["access-control-allow-methods"]
    assert "authorization" in preflight.headers["access-control-allow-headers"].lower()


def test_workforce_task_patch_preflight_is_allowed_without_authentication():
    preflight = TestClient(app).options("/api/v1/workforce/tasks/2", headers={
        "Origin": "http://localhost:3000",
        "Access-Control-Request-Method": "PATCH",
        "Access-Control-Request-Headers": "content-type",
    })

    assert preflight.status_code == 200, preflight.text
    assert preflight.headers["access-control-allow-origin"] == "http://localhost:3000"
    assert preflight.headers["access-control-allow-credentials"] == "true"
    assert "PATCH" in preflight.headers["access-control-allow-methods"]
    assert "content-type" in preflight.headers["access-control-allow-headers"].lower()


def test_development_origin_allowlist_is_exact_and_production_stays_explicit(monkeypatch):
    monkeypatch.setenv("FRONTEND_ORIGIN", "https://demo.example")
    monkeypatch.setenv("APP_ENV", "development")
    assert allowed_origins() == {
        "https://demo.example", "https://restaurantai-1nh7.vercel.app",
        "https://restaurantai-orpin.vercel.app", "http://localhost:3000", "http://127.0.0.1:3000",
    }

    monkeypatch.setenv("APP_ENV", "production")
    assert allowed_origins() == {
        "https://demo.example", "https://restaurantai-1nh7.vercel.app",
        "https://restaurantai-orpin.vercel.app",
    }


@pytest.mark.parametrize("origin", [
    "https://restaurantai-1nh7.vercel.app",
    "https://restaurantai-orpin.vercel.app",
])
def test_both_production_frontends_pass_credentialed_cors_and_csrf(origin):
    health = client.get("/health", headers={"Origin": origin})
    assert health.status_code == 200 and health.json()["status"] == "ok"
    assert health.headers["access-control-allow-origin"] == origin
    assert health.headers["access-control-allow-credentials"] == "true"

    preflight = client.options("/api/v1/restaurants", headers={
        "Origin": origin,
        "Access-Control-Request-Method": "POST",
        "Access-Control-Request-Headers": "content-type,authorization",
    })
    assert preflight.status_code == 200
    assert preflight.headers["access-control-allow-origin"] == origin
    assert preflight.headers["access-control-allow-credentials"] == "true"

    response = client.post("/api/v1/restaurants", json={"name": "Production Origin Kitchen"}, headers={"Origin": origin})
    assert response.status_code == 201

def test_auth_legacy_scrypt_hash_is_accepted_then_rehashed(monkeypatch):
    import app.auth as auth_module
    password = "legacy-long-test-password"
    monkeypatch.setattr(auth_module, "SCRYPT_P", 1)
    legacy_hash = auth_module.hash_password(password)
    monkeypatch.setattr(auth_module, "SCRYPT_P", 5)
    assert auth_module.verify_password(password, legacy_hash)
    assert auth_module.needs_password_rehash(legacy_hash)
    user = User(email="legacy@example.com", password_hash=legacy_hash)
    with TestingSession() as db:
        db.add(user)
        db.commit()
    response = client.post("/api/v1/auth/login", json={"email": "legacy@example.com", "password": password})
    assert response.status_code == 200
    with TestingSession() as db:
        updated = db.scalar(select(User).where(User.email == "legacy@example.com"))
        assert updated.password_hash.split("$")[3] == "5"

def test_auth_protects_restaurant_campaign_and_dashboard_routes_from_anonymous_users():
    anonymous = TestClient(app, headers={"Origin": "http://localhost:3000"})
    assert anonymous.get("/api/v1/restaurants").status_code == 401
    assert anonymous.get("/api/v1/campaigns").status_code == 401
    assert anonymous.get("/api/v1/dashboard/summary").status_code == 401

def sample_context():
    return ({"name":"Milda Kitchen","restaurant_type":"Modern Latvian","location":"Riga","description":"Seasonal Latvian cooking","brand_tone":"warm"}, {"name":"Spring menu","objective":"Increase weekday visits","target_audience":"Riga locals","budget":1200,"start_date":"2026-05-01","end_date":"2026-05-31"})

def test_exactly_eight_agent_definitions_and_mock_outputs():
    assert len(AGENT_DEFINITIONS) == 8
    output = MockProvider().generate("Content Creator", AGENT_DEFINITIONS["Content Creator"].system_instructions, {"restaurant":sample_context()[0],"campaign":sample_context()[1]})
    assert output["cta"] and "Milda Kitchen" in output["copy"]

def test_workflow_coordinates_six_specialists_and_qa():
    restaurant, campaign = sample_context()
    result = run_campaign(restaurant, campaign, MockProvider())
    assert len(SPECIALIST_ORDER) == 6
    assert set(result["outputs"]) == set(SPECIALIST_ORDER + ["Quality Assurance", "Project Manager"])
    assert result["progress"][0]["agent"] == "Project Manager"
    assert result["progress"][0]["status"] == "completed"
    assert result["progress"][-1]["agent"] == "Project Manager"
    assert result["qa_feedback"]["approved"] is True
    assert result["provider"] == result["mode"] == "mock"
    assert len(result["progress"]) == 9
    assert set(result["outputs"]) == {"Market Research", "Marketing Strategist", "Content Creator", "SEO", "Social Media", "Analytics", "Quality Assurance", "Project Manager"}


def test_workflow_resume_retries_failed_agent_skips_saved_work_and_orders_qa(monkeypatch):
    delegate = MockProvider()
    restaurant, campaign = sample_context()
    class FailOnceProvider:
        name = "mock"
        mode = "mock"
        def __init__(self):
            self.failed = False
            self.calls = []
        def generate(self, agent, system_instructions, context):
            self.calls.append(agent)
            if agent == "Marketing Strategist" and not self.failed:
                self.failed = True
                raise RuntimeError("temporary mock failure")
            if agent == "Quality Assurance":
                assert all(name in context["agent_outputs"] for name in SPECIALIST_ORDER)
            if agent == "Project Manager":
                assert all(name in context["agent_outputs"] for name in SPECIALIST_ORDER)
                assert "Quality Assurance" in context["agent_outputs"]
            return delegate.generate(agent, system_instructions, context)

    provider = FailOnceProvider()
    with pytest.raises(CampaignRunError) as failed:
        run_campaign(restaurant, campaign, provider)
    saved_market_research = failed.value.outputs["Market Research"]
    assert provider.calls == ["Market Research", "Marketing Strategist"]

    result = run_campaign(
        restaurant,
        campaign,
        provider,
        resume_outputs=failed.value.outputs,
        prior_progress=failed.value.progress,
        retry_failed_agent=True,
    )

    assert provider.calls[2:] == ["Marketing Strategist", *SPECIALIST_ORDER[2:], "Quality Assurance", "Project Manager"]
    assert result["outputs"]["Market Research"] == saved_market_research
    assert result["status"] == "completed"
    assert any(step["status"] == "retry_requested" for step in result["progress"])


def test_workflow_checkpoints_each_saved_agent_output():
    restaurant, campaign = sample_context()
    checkpoints = []
    result = run_campaign(restaurant, campaign, MockProvider(), on_checkpoint=lambda outputs, progress: checkpoints.append((outputs, progress)))
    assert len(checkpoints) == 17
    assert [len(checkpoints[i][0]) for i in range(1, len(checkpoints), 2)] == list(range(1, 9))
    assert checkpoints[-1][0] == result["outputs"]

def test_provider_defaults_to_mock_without_key_and_selects_openai_with_key(monkeypatch):
    monkeypatch.delenv("AI_PROVIDER", raising=False)
    monkeypatch.delenv("OPENAI_API_KEY", raising=False)
    monkeypatch.delenv("GEMINI_API_KEY", raising=False)
    assert isinstance(get_provider(), MockProvider)
    monkeypatch.setenv("OPENAI_API_KEY", "test-secret")
    monkeypatch.setenv("OPENAI_MODEL", "test-model")
    provider = get_provider()
    assert isinstance(provider, OpenAIProvider)
    assert provider.model == "test-model"
    assert provider.api_key == "test-secret"

def test_provider_auto_selects_gemini_only_when_it_is_the_only_key(monkeypatch):
    monkeypatch.delenv("AI_PROVIDER", raising=False)
    monkeypatch.delenv("OPENAI_API_KEY", raising=False)
    monkeypatch.setenv("GEMINI_API_KEY", "test-gemini-secret")
    assert isinstance(get_provider(), GeminiProvider)

    monkeypatch.setenv("OPENAI_API_KEY", "test-openai-secret")
    assert isinstance(get_provider(), MockProvider), "Ambiguous credentials require explicit AI_PROVIDER selection."

def test_explicit_openai_without_key_returns_configuration_error(monkeypatch):
    monkeypatch.setenv("AI_PROVIDER", "openai")
    monkeypatch.delenv("OPENAI_API_KEY", raising=False)
    with pytest.raises(RuntimeError, match="OPENAI_API_KEY"):
        get_provider()

def test_gemini_provider_configuration_and_model_default(monkeypatch):
    monkeypatch.setenv("AI_PROVIDER", "gemini")
    monkeypatch.setenv("GEMINI_API_KEY", "gemini-test-key")
    monkeypatch.delenv("GEMINI_MODEL", raising=False)
    provider = get_provider()
    assert isinstance(provider, GeminiProvider)
    assert provider.name == "gemini" and provider.mode == "live"
    assert provider.model == "gemini-3.8-flash"
    monkeypatch.setenv("GEMINI_MODEL", "gemini-test-model")
    assert get_provider().model == "gemini-test-model"

def test_explicit_gemini_without_key_returns_configuration_error(monkeypatch):
    monkeypatch.setenv("AI_PROVIDER", "gemini")
    monkeypatch.delenv("GEMINI_API_KEY", raising=False)
    with pytest.raises(RuntimeError, match="GEMINI_API_KEY"):
        get_provider()

def test_openai_provider_parses_structured_response_without_network(monkeypatch):
    import app.agents.providers as providers
    captured = {}
    class Response:
        def raise_for_status(self):
            return None
        def json(self):
            return {"choices": [{"message": {"content": '{"primary_keyword":"cafe in Riga"}'}}]}
    def fake_post(url, **kwargs):
        captured.update({"url": url, **kwargs})
        return Response()
    monkeypatch.setattr(providers.httpx, "post", fake_post)
    provider = OpenAIProvider("server-secret", "test-model")
    output = provider.generate("SEO", "Create local SEO", {"campaign": {"objective": "More visits"}})
    assert output["primary_keyword"] == "cafe in Riga"
    assert captured["url"] == "https://api.openai.com/v1/chat/completions"
    assert captured["json"]["model"] == "test-model"
    assert captured["json"]["response_format"] == {"type": "json_object"}
    assert captured["timeout"] == 60
    assert captured["headers"]["Authorization"] == "Bearer server-secret"
    assert "More visits" in captured["json"]["messages"][1]["content"]

@pytest.mark.parametrize(("status_code", "error", "category"), [
    (401, {"code": "invalid_api_key", "type": "invalid_request_error", "message": "Incorrect API key provided: openai-test-key-placeholder"}, "authentication"),
    (429, {"code": "insufficient_quota", "type": "insufficient_quota", "message": "You exceeded your current quota."}, "quota"),
    (429, {"code": "rate_limit_exceeded", "type": "rate_limit_error", "message": "Please retry after a short wait."}, "rate_limit"),
    (404, {"code": "model_not_found", "type": "invalid_request_error", "message": "The requested model was not found."}, "invalid_model"),
    (503, {"code": "server_error", "type": "api_error", "message": "The provider is temporarily unavailable."}, "temporary"),
])
def test_openai_provider_classifies_and_safely_logs_failures(monkeypatch, caplog, status_code, error, category):
    import app.agents.providers as providers
    api_key = "openai-test-key-placeholder"
    response = httpx.Response(
        status_code,
        json={"error": error},
        request=httpx.Request("POST", "https://api.openai.com/v1/chat/completions"),
    )
    monkeypatch.setattr(providers.httpx, "post", lambda *args, **kwargs: response)
    with pytest.raises(OpenAIProviderError) as raised:
        OpenAIProvider(api_key, "test-model").generate("SEO", "Create local SEO", {"campaign": {}})

    failure = raised.value
    assert failure.category == category
    assert failure.status_code == status_code
    assert failure.error_code == error["code"]
    assert failure.error_type == error["type"]
    assert f"status={status_code}" in caplog.text
    assert f"error_code={error['code']}" in caplog.text
    assert f"error_type={error['type']}" in caplog.text
    assert api_key not in caplog.text
    assert "Authorization" not in caplog.text
    assert failure.public_message not in caplog.text

def test_provider_log_redacts_bearer_and_api_key_patterns(monkeypatch, caplog):
    import app.agents.providers as providers
    api_key = "openai-test-key-placeholder"
    response = httpx.Response(
        401,
        json={"error": {"code": "invalid_api_key", "type": "authentication_error", "message": f"Rejected Bearer {api_key}"}},
        request=httpx.Request("POST", "https://api.openai.com/v1/chat/completions"),
    )
    monkeypatch.setattr(providers.httpx, "post", lambda *args, **kwargs: response)
    with pytest.raises(OpenAIProviderError):
        OpenAIProvider(api_key, "test-model").generate("SEO", "Create local SEO", {})
    assert api_key not in caplog.text
    assert "Bearer [REDACTED]" in caplog.text

def test_openai_timeout_is_safely_classified_and_logged(monkeypatch, caplog):
    import app.agents.providers as providers
    monkeypatch.setattr(providers.httpx, "post", lambda *args, **kwargs: (_ for _ in ()).throw(httpx.ReadTimeout("read timed out")))
    with pytest.raises(OpenAIProviderError) as raised:
        OpenAIProvider("server-secret", "test-model").generate("SEO", "Create local SEO", {})
    assert raised.value.category == "temporary"
    assert raised.value.status_code is None
    assert "status=none" in caplog.text
    assert "error_code=timeout" in caplog.text
    assert "error_type=ReadTimeout" in caplog.text
    assert "server-secret" not in caplog.text


def _gemini_success_response(output):
    return httpx.Response(
        200,
        json={"candidates": [{"content": {"parts": [{"text": json.dumps(output)}]}}]},
        request=httpx.Request("POST", "https://generativelanguage.googleapis.com/v1beta/models/gemini-2.5-flash:generateContent"),
    )


def test_gemini_content_creator_parses_valid_json_response(monkeypatch):
    import app.agents.providers as providers
    output = {"caption": "Fresh flavors, made for your table.", "hashtags": ["#LocalEats"], "short_description": "A neighborhood favorite.", "language": "English"}
    monkeypatch.setattr(providers.httpx, "post", lambda *args, **kwargs: httpx.Response(
        200,
        json={"candidates": [{"content": {"parts": [{"text": "```json\n" + json.dumps(output) + "\n```"}]}}]},
        request=httpx.Request("POST", "https://generativelanguage.googleapis.com/v1beta/models/test:generateContent"),
    ))
    result = GeminiProvider("fake-test-key", "test-model").generate("Content Creator", "Return JSON", {"brief": "Dinner"})
    assert result == output


def test_gemini_malformed_json_error_contains_safe_diagnostics(monkeypatch, caplog):
    import app.agents.providers as providers
    monkeypatch.setattr(providers.httpx, "post", lambda *args, **kwargs: httpx.Response(
        200,
        json={"candidates": [{"finishReason": "STOP", "content": {"parts": [{"text": '{"caption":'}]}}]},
        request=httpx.Request("POST", "https://generativelanguage.googleapis.com/v1beta/models/test:generateContent"),
    ))
    with pytest.raises(GeminiProviderError) as raised:
        GeminiProvider("fake-test-key", "test-model").generate("Content Creator", "Return JSON", {})
    metadata = raised.value.diagnostic_metadata()
    assert raised.value.category == "malformed_response"
    assert metadata["failure_stage"] == "response_parse"
    assert metadata["parse_reason"] == "invalid_json"
    assert metadata["candidate_count"] == 1
    assert metadata["finish_reason"] == "STOP"
    assert "caption" not in caplog.text
    assert "fake-test-key" not in caplog.text


def test_content_creator_retries_missing_fields_and_succeeds(monkeypatch):
    calls = []
    class MissingThenValid:
        name, mode = "gemini", "live"
        def generate(self, agent, instructions, context):
            calls.append(instructions)
            if len(calls) == 1:
                return {"caption": "Incomplete"}
            return {"caption": "A fresh plate awaits.", "hashtags": [], "short_description": "Made fresh.", "language": "English"}

    monkeypatch.setattr("app.api.agents.get_provider", lambda: MissingThenValid())
    restaurant = client.post("/api/v1/restaurants", json={"name": "Structured Output Kitchen"}).json()
    response = client.post("/api/v1/agents/content-creator/execute", json={
        "restaurant_id": restaurant["id"], "inputs": {"brief": "Write a welcoming dinner caption", "platform": "instagram", "language": "English"},
    })
    assert response.status_code == 200, response.text
    assert response.json()["status"] == "completed"
    assert response.json()["output"]["caption"] == "A fresh plate awaits."
    assert len(calls) == 2
    assert "caption" in calls[0] and "hashtags" in calls[0] and "Return every required key" in calls[0]
    assert "previous response" in calls[1]


def test_content_creator_retries_malformed_gemini_json(monkeypatch):
    import app.agents.providers as providers
    requests = []
    output = {"caption": "A fresh plate awaits.", "hashtags": ["#LocalEats"], "short_description": "Made fresh.", "language": "English"}
    def fake_post(url, **kwargs):
        requests.append(kwargs["json"])
        if len(requests) == 1:
            return httpx.Response(200, json={"candidates": [{"content": {"parts": [{"text": '{"caption":'}]}}]}, request=httpx.Request("POST", url))
        return _gemini_success_response(output)

    monkeypatch.setattr(providers.httpx, "post", fake_post)
    monkeypatch.setattr("app.api.agents.get_provider", lambda: GeminiProvider("fake-test-key", "test-model"))
    restaurant = client.post("/api/v1/restaurants", json={"name": "Malformed JSON Kitchen"}).json()
    response = client.post("/api/v1/agents/content-creator/execute", json={
        "restaurant_id": restaurant["id"], "inputs": {"brief": "Write a welcoming dinner caption", "platform": "instagram", "language": "English"},
    })
    assert response.status_code == 200, response.text
    assert response.json()["status"] == "completed"
    assert response.json()["output"] == output
    assert len(requests) == 2
    schema = requests[0]["generationConfig"]["responseJsonSchema"]
    assert schema["required"] == ["caption", "hashtags", "short_description", "language"]
    assert schema["properties"]["hashtags"] == {"type": "array"}
    assert "_response_json_schema" not in requests[0]["contents"][0]["parts"][0]["text"]


def test_content_creator_retry_exhaustion_remains_failed(monkeypatch):
    calls = []
    class AlwaysMissingFields:
        name, mode = "gemini", "live"
        def generate(self, agent, instructions, context):
            calls.append(True)
            return {"caption": "This is not a complete response."}

    monkeypatch.setattr("app.api.agents.get_provider", lambda: AlwaysMissingFields())
    restaurant = client.post("/api/v1/restaurants", json={"name": "Retry Exhaustion Kitchen"}).json()
    response = client.post("/api/v1/agents/content-creator/execute", json={
        "restaurant_id": restaurant["id"], "inputs": {"brief": "Write a welcoming dinner caption", "platform": "instagram", "language": "English"},
    })
    assert response.status_code == 200, response.text
    assert response.json()["status"] == "failed"
    assert response.json()["error"] == "Agent response field 'hashtags' must be list"
    assert len(calls) == 2


@pytest.mark.parametrize("api_key", [
    "gemini-test-key-legacy",
    "gemini-test-key-aq",
], ids=["legacy-key-placeholder", "new-key-placeholder"])
def test_gemini_uses_official_generate_content_json_request(monkeypatch, api_key):
    import app.agents.providers as providers
    captured = {}
    output = {"primary_keyword": "cafe in Riga", "supporting_keywords": [], "title_tag": "Cafe", "meta_description": "Visit", "landing_page_slug": "/cafe", "recommendations": []}
    def fake_post(url, **kwargs):
        captured.update({"url": url, **kwargs})
        return _gemini_success_response(output)
    monkeypatch.setattr(providers.httpx, "post", fake_post)
    result = GeminiProvider(api_key, "gemini-2.5-flash").generate("SEO", "Create local SEO", {"campaign": {"objective": "More visits"}})
    assert result == output
    assert captured["url"] == "https://generativelanguage.googleapis.com/v1beta/models/gemini-2.5-flash:generateContent"
    assert captured["headers"]["x-goog-api-key"] == api_key
    assert "key=" not in captured["url"]
    assert captured["json"]["generationConfig"]["responseMimeType"] == "application/json"
    assert captured["json"]["systemInstruction"]["parts"][0]["text"].startswith("Create local SEO")
    assert "More visits" in captured["json"]["contents"][0]["parts"][0]["text"]
    assert captured["timeout"] == 60


def test_gemini_retries_503_then_succeeds_with_exponential_backoff(monkeypatch):
    import app.agents.providers as providers
    calls = []
    delays = []
    retries = []
    output = {"primary_keyword": "cafe", "supporting_keywords": [], "title_tag": "Cafe", "meta_description": "Visit", "landing_page_slug": "/cafe", "recommendations": []}
    def fake_post(url, **kwargs):
        calls.append(url)
        if len(calls) == 1:
            return httpx.Response(503, json={"error": {"code": 503, "status": "UNAVAILABLE", "message": "Try again."}}, request=httpx.Request("POST", url))
        return _gemini_success_response(output)
    monkeypatch.setattr(providers.httpx, "post", fake_post)
    monkeypatch.setattr(providers.time, "sleep", delays.append)
    provider = GeminiProvider("fake-key", "test-model")
    provider.retry_observer = lambda *event: retries.append(event)

    assert provider.generate("SEO", "Create local SEO", {"campaign": {}}) == output
    assert len(calls) == 2
    assert delays == [5]
    assert retries == [("SEO", 1, 5, 503, "UNAVAILABLE")]


def test_gemini_retries_repeated_503_three_times_then_fails(monkeypatch):
    import app.agents.providers as providers
    delays = []
    calls = []
    def fake_post(url, **kwargs):
        calls.append(url)
        return httpx.Response(503, json={"error": {"code": 503, "status": "UNAVAILABLE", "message": "Try again."}}, request=httpx.Request("POST", url))
    monkeypatch.setattr(providers.httpx, "post", fake_post)
    monkeypatch.setattr(providers.time, "sleep", delays.append)

    with pytest.raises(GeminiProviderError) as raised:
        GeminiProvider("fake-key", "test-model").generate("SEO", "Create local SEO", {})

    assert len(calls) == 4  # initial request plus three retries
    assert delays == [5, 15, 30]
    assert raised.value.status_code == 503
    assert raised.value.error_type == "UNAVAILABLE"


@pytest.mark.parametrize("status_code", [429, 500, 502])
def test_gemini_retries_each_configured_transient_http_status(monkeypatch, status_code):
    import app.agents.providers as providers
    calls = []
    delays = []
    def fake_post(url, **kwargs):
        calls.append(url)
        return httpx.Response(status_code, json={"error": {"code": status_code, "status": "RESOURCE_EXHAUSTED" if status_code == 429 else "UNAVAILABLE", "message": "Temporary failure."}}, request=httpx.Request("POST", url))
    monkeypatch.setattr(providers.httpx, "post", fake_post)
    monkeypatch.setattr(providers.time, "sleep", delays.append)

    with pytest.raises(GeminiProviderError):
        GeminiProvider("fake-key", "test-model").generate("SEO", "Create local SEO", {})

    assert len(calls) == 4
    assert delays == [5, 15, 30]


def test_gemini_retries_transient_network_error_then_succeeds(monkeypatch):
    import app.agents.providers as providers
    calls = []
    delays = []
    output = {"primary_keyword": "cafe", "supporting_keywords": [], "title_tag": "Cafe", "meta_description": "Visit", "landing_page_slug": "/cafe", "recommendations": []}
    def fake_post(url, **kwargs):
        calls.append(url)
        if len(calls) == 1:
            raise httpx.ConnectError("transient", request=httpx.Request("POST", url))
        return _gemini_success_response(output)
    monkeypatch.setattr(providers.httpx, "post", fake_post)
    monkeypatch.setattr(providers.time, "sleep", delays.append)

    assert GeminiProvider("fake-key", "test-model").generate("SEO", "Create local SEO", {}) == output
    assert len(calls) == 2
    assert delays == [5]


@pytest.mark.parametrize("api_key", [
    "gemini-test-secret-legacy",
    "gemini-test-secret-aq",
], ids=["legacy-key-placeholder", "new-key-placeholder"])
def test_gemini_key_is_redacted_from_mocked_provider_errors(monkeypatch, caplog, api_key):
    import app.agents.providers as providers
    response = httpx.Response(
        401,
        json={"error": {"code": 401, "status": "UNAUTHENTICATED", "message": f"Rejected credential {api_key}"}},
        request=httpx.Request("POST", "https://generativelanguage.googleapis.com/v1beta/models/gemini-2.5-flash:generateContent"),
    )
    monkeypatch.setattr(providers.httpx, "post", lambda *args, **kwargs: response)

    with pytest.raises(GeminiProviderError) as raised:
        GeminiProvider(api_key).generate("SEO", "Create local SEO", {})

    assert api_key not in caplog.text
    assert api_key not in raised.value.diagnostic_message
    assert "[REDACTED]" in raised.value.diagnostic_message


def test_gemini_runs_all_eight_roles_with_validated_json(monkeypatch):
    import app.agents.providers as providers
    fixture_provider = MockProvider()
    calls = []
    def fake_post(url, **kwargs):
        context = json.loads(kwargs["json"]["contents"][0]["parts"][0]["text"])
        agent = context["agent"]["name"]
        calls.append(agent)
        output = fixture_provider.generate(agent, "", context)
        return _gemini_success_response(output)
    monkeypatch.setattr(providers.httpx, "post", fake_post)
    from app.agents.workflow import run_campaign
    restaurant, campaign = sample_context()
    result = run_campaign(restaurant, campaign, GeminiProvider("gemini-test-key"))
    assert set(result["outputs"]) == set(SPECIALIST_ORDER + ["Quality Assurance", "Project Manager"])
    assert calls == SPECIALIST_ORDER + ["Quality Assurance", "Project Manager"]
    assert result["qa_feedback"]["approved"] is True
    assert result["provider"] == "gemini" and result["mode"] == "live"


@pytest.mark.parametrize(("status_code", "error", "category"), [
    (400, {"code": 400, "status": "INVALID_ARGUMENT", "message": "API key not valid. Please pass a valid API key."}, "authentication"),
    (400, {"code": 400, "status": "INVALID_ARGUMENT", "message": "Invalid generateContent request format."}, "invalid_request"),
    (401, {"code": 401, "status": "UNAUTHENTICATED", "message": "Request is unauthenticated."}, "authentication"),
    (403, {"code": 403, "status": "PERMISSION_DENIED", "message": "Gemini API access is not enabled for this key."}, "permission"),
    (429, {"code": 429, "status": "RESOURCE_EXHAUSTED", "message": "Quota exceeded for this project.", "details": [{"reason": "QUOTA_EXCEEDED"}]}, "quota"),
    (429, {"code": 429, "status": "RESOURCE_EXHAUSTED", "message": "Rate limit exceeded.", "details": [{"reason": "RATE_LIMIT_EXCEEDED"}]}, "rate_limit"),
    (404, {"code": 404, "status": "NOT_FOUND", "message": "Model gemini-no-such-model was not found."}, "invalid_model"),
    (503, {"code": 503, "status": "UNAVAILABLE", "message": "Gemini is temporarily unavailable."}, "temporary"),
])
def test_gemini_classifies_provider_errors_without_logging_key(monkeypatch, caplog, status_code, error, category):
    import app.agents.providers as providers
    monkeypatch.setattr(providers.time, "sleep", lambda _delay: None)
    calls = []
    api_key = "gemini-test-secret-placeholder"
    response = httpx.Response(
        status_code,
        json={"error": error},
        request=httpx.Request("POST", "https://generativelanguage.googleapis.com/v1beta/models/gemini-2.5-flash:generateContent"),
    )
    def fake_post(*args, **kwargs):
        calls.append(True)
        return response
    monkeypatch.setattr(providers.httpx, "post", fake_post)
    with pytest.raises(GeminiProviderError) as raised:
        GeminiProvider(api_key).generate("SEO", "Create local SEO", {})
    assert raised.value.category == category
    assert raised.value.status_code == status_code
    assert f"Gemini request failed status={status_code}" in caplog.text
    assert f"error_type={error['status']}" in caplog.text
    assert api_key not in caplog.text
    assert "x-goog-api-key" not in caplog.text
    assert len(calls) == (4 if status_code in {429, 503} else 1)


def test_gemini_handles_timeout_and_malformed_json_separately(monkeypatch, caplog):
    import app.agents.providers as providers
    monkeypatch.setattr(providers.time, "sleep", lambda _delay: None)
    monkeypatch.setattr(providers.httpx, "post", lambda *args, **kwargs: (_ for _ in ()).throw(httpx.ReadTimeout("request timed out")))
    with pytest.raises(GeminiProviderError) as timeout_error:
        GeminiProvider("gemini-test-key").generate("SEO", "Create local SEO", {})
    assert timeout_error.value.category == "timeout"
    assert "Gemini request failed status=none error_code=timeout" in caplog.text

    monkeypatch.setattr(providers.httpx, "post", lambda *args, **kwargs: httpx.Response(
        200,
        json={"candidates": [{"content": {"parts": [{"text": "not-json"}]}}]},
        request=httpx.Request("POST", "https://generativelanguage.googleapis.com/v1beta/models/gemini-2.5-flash:generateContent"),
    ))
    with pytest.raises(GeminiProviderError) as malformed_error:
        GeminiProvider("gemini-test-key").generate("SEO", "Create local SEO", {})
    assert malformed_error.value.category == "malformed_response"
    assert "error_code=malformed_response" in caplog.text


def test_gemini_failed_campaign_is_persisted_and_retryable_with_mocked_api(monkeypatch):
    import app.agents.providers as providers
    monkeypatch.setenv("AI_PROVIDER", "gemini")
    monkeypatch.setenv("GEMINI_API_KEY", "gemini-test-key")
    monkeypatch.setenv("GEMINI_MODEL", "gemini-2.5-flash")
    monkeypatch.setattr(providers.time, "sleep", lambda _delay: None)
    request_count = 0
    fixture_provider = MockProvider()
    def fake_post(url, **kwargs):
        nonlocal request_count
        request_count += 1
        if request_count <= 4:
            return httpx.Response(
                429,
                json={"error": {"code": 429, "status": "RESOURCE_EXHAUSTED", "message": "Quota exceeded.", "details": [{"reason": "QUOTA_EXCEEDED"}]}},
                request=httpx.Request("POST", url),
            )
        context = json.loads(kwargs["json"]["contents"][0]["parts"][0]["text"])
        agent = context["agent"]["name"]
        return _gemini_success_response(fixture_provider.generate(agent, "", context))
    monkeypatch.setattr(providers.httpx, "post", fake_post)
    restaurant = client.post("/api/v1/restaurants", json={"name": "Gemini Kitchen"}).json()
    payload = {"restaurant_id": restaurant["id"], "name": "Gemini launch", "objective": "Increase local visits", "target_audience": "Nearby diners", "budget": 500, "start_date": "2026-06-01", "end_date": "2026-06-30"}
    failed = client.post("/api/v1/campaigns", json=payload)
    assert failed.status_code == 502
    detail = failed.json()["detail"]
    assert detail["category"] == "quota"
    saved = client.get(f"/api/v1/campaigns/{detail['campaign_id']}").json()
    assert saved["status"] == "failed" and saved["provider"] == "gemini"
    retried = client.post(f"/api/v1/campaigns/{detail['campaign_id']}/retry")
    assert retried.status_code == 200
    assert retried.json()["status"] == "completed"
    assert retried.json()["provider"] == "gemini"


@pytest.mark.parametrize(("status_code", "error", "category", "google_status", "google_code"), [
    (400, {"code": 400, "status": "INVALID_ARGUMENT", "message": "Invalid generateContent request format."}, "invalid_request", "INVALID_ARGUMENT", "400"),
    (403, {"code": 403, "status": "PERMISSION_DENIED", "message": "Gemini API access is not enabled."}, "permission", "PERMISSION_DENIED", "403"),
    (404, {"code": 404, "status": "NOT_FOUND", "message": "Model was not found."}, "invalid_model", "NOT_FOUND", "404"),
    (429, {"code": 429, "status": "RESOURCE_EXHAUSTED", "message": "Quota exceeded.", "details": [{"reason": "QUOTA_EXCEEDED"}]}, "quota", "RESOURCE_EXHAUSTED", "429"),
])
def test_gemini_failure_diagnostics_are_sanitized_and_persisted(
    monkeypatch, caplog, status_code, error, category, google_status, google_code
):
    import app.agents.providers as providers
    monkeypatch.setattr(providers.time, "sleep", lambda _delay: None)
    api_key = "gemini-test-key-placeholder"
    if status_code == 403:
        error["message"] = f"Denied key {api_key}; Bearer another-secret; request audience Nearby diners"
    response = httpx.Response(
        status_code,
        json={"error": error},
        request=httpx.Request("POST", "https://generativelanguage.googleapis.com/v1beta/models/test-model:generateContent"),
    )
    monkeypatch.setattr(providers.httpx, "post", lambda *args, **kwargs: response)
    monkeypatch.setenv("AI_PROVIDER", "gemini")
    monkeypatch.setenv("GEMINI_API_KEY", api_key)
    monkeypatch.setenv("GEMINI_MODEL", "test-model")

    restaurant = client.post("/api/v1/restaurants", json={"name": "Diagnostic Kitchen"}).json()
    payload = {"restaurant_id": restaurant["id"], "name": "Diagnostic campaign", "objective": "Investigate provider failure", "target_audience": "Nearby diners", "budget": 500, "start_date": "2026-06-01", "end_date": "2026-06-30"}
    failed = client.post("/api/v1/campaigns", json=payload)

    assert failed.status_code == 502
    detail = failed.json()["detail"]
    assert detail["category"] == category
    assert "Gemini" in detail["message"]
    diagnostic = detail["diagnostic"]
    assert diagnostic["http_status"] == status_code
    assert diagnostic["google_status"] == google_status
    assert diagnostic["google_code"] == google_code
    assert diagnostic["message"]
    if status_code == 403:
        assert "Nearby diners" not in diagnostic["message"]
    assert api_key not in failed.text and api_key not in caplog.text
    assert "x-goog-api-key" not in failed.text and "x-goog-api-key" not in caplog.text
    assert "another-secret" not in failed.text and "Bearer another-secret" not in caplog.text

    campaign_id = detail["campaign_id"]
    saved = client.get(f"/api/v1/campaigns/{campaign_id}").json()
    failed_step = next(step for step in saved["workflow_progress"] if step["status"] == "failed")
    assert failed_step["diagnostic"] == diagnostic
    assert api_key not in json.dumps(saved["workflow_progress"])


@pytest.mark.parametrize("network_error", [httpx.ConnectError, httpx.ReadTimeout], ids=["connect", "timeout"])
def test_gemini_network_failure_diagnostic_is_sanitized_and_persisted(monkeypatch, network_error):
    import app.agents.providers as providers
    monkeypatch.setattr(providers.time, "sleep", lambda _delay: None)
    api_key = "gemini-network-test-key-placeholder"
    monkeypatch.setenv("AI_PROVIDER", "gemini")
    monkeypatch.setenv("GEMINI_API_KEY", api_key)
    monkeypatch.setenv("GEMINI_MODEL", "test-model")
    def fail_request(url, **kwargs):
        raise network_error("connection failed", request=httpx.Request("POST", url))
    monkeypatch.setattr(providers.httpx, "post", fail_request)

    restaurant = client.post("/api/v1/restaurants", json={"name": "Network Kitchen"}).json()
    payload = {"restaurant_id": restaurant["id"], "name": "Network campaign", "objective": "Investigate network failure", "target_audience": "Nearby diners", "budget": 500, "start_date": "2026-06-01", "end_date": "2026-06-30"}
    failed = client.post("/api/v1/campaigns", json=payload)

    assert failed.status_code == 502
    detail = failed.json()["detail"]
    assert detail["category"] in {"temporary", "timeout"}
    assert "could not be reached" in detail["message"].lower() or "timed out" in detail["message"].lower()
    diagnostic = detail["diagnostic"]
    assert diagnostic["http_status"] is None
    assert diagnostic["google_status"] is None and diagnostic["google_code"] is None
    assert diagnostic["message"]
    saved = client.get(f"/api/v1/campaigns/{detail['campaign_id']}").json()
    failed_step = next(step for step in saved["workflow_progress"] if step["status"] == "failed")
    assert failed_step["diagnostic"] == diagnostic
    assert api_key not in failed.text and api_key not in json.dumps(saved["workflow_progress"])

@pytest.mark.parametrize(("status_code", "error", "category", "message_part"), [
    (401, {"code": "invalid_api_key", "type": "authentication_error", "message": "Invalid key."}, "authentication", "authentication failed"),
    (429, {"code": "insufficient_quota", "type": "insufficient_quota", "message": "Quota exceeded."}, "quota", "billing"),
    (429, {"code": "rate_limit_exceeded", "type": "rate_limit_error", "message": "Slow down."}, "rate_limit", "rate limit"),
    (404, {"code": "model_not_found", "type": "invalid_request_error", "message": "Unknown model."}, "invalid_model", "model is unavailable"),
    (503, {"code": "server_error", "type": "api_error", "message": "Unavailable."}, "temporary", "temporarily unavailable"),
])
def test_campaign_api_persists_classified_provider_failures(monkeypatch, status_code, error, category, message_part):
    import app.agents.providers as providers
    monkeypatch.setenv("AI_PROVIDER", "openai")
    monkeypatch.setenv("OPENAI_API_KEY", "test-secret-key")
    monkeypatch.setenv("OPENAI_MODEL", "test-model")
    response = httpx.Response(
        status_code,
        json={"error": error},
        request=httpx.Request("POST", "https://api.openai.com/v1/chat/completions"),
    )
    monkeypatch.setattr(providers.httpx, "post", lambda *args, **kwargs: response)
    restaurant = client.post("/api/v1/restaurants", json={"name": "Diagnostic Kitchen"}).json()
    payload = {"restaurant_id": restaurant["id"], "name": "Diagnostic launch", "objective": "Increase local visits", "target_audience": "Nearby diners", "budget": 500, "start_date": "2026-06-01", "end_date": "2026-06-30"}

    result = client.post("/api/v1/campaigns", json=payload)
    assert result.status_code == 502
    detail = result.json()["detail"]
    assert detail["category"] == category
    assert message_part in detail["message"].lower()
    saved = client.get(f"/api/v1/campaigns/{detail['campaign_id']}").json()
    assert saved["status"] == "failed"
    assert saved["provider"] == "openai"
    assert saved["mode"] == "live"
    assert saved["workflow_progress"][-1]["status"] == "failed"

def test_workflow_rejects_missing_required_agent_fields():
    class InvalidProvider:
        name = "mock"
        mode = "mock"
        def generate(self, agent, system_instructions, context):
            return {}
    restaurant, campaign = sample_context()
    with pytest.raises(CampaignRunError, match="Missing required fields") as error:
        run_campaign(restaurant, campaign, InvalidProvider())
    assert error.value.agent == "Market Research"
    assert error.value.progress[-1]["status"] == "failed"
    assert error.value.outputs == {}

def test_campaign_create_persists_results_and_qa():
    restaurant = client.post("/api/v1/restaurants", json={"name":"Milda Kitchen","restaurant_type":"Modern Latvian","location":"Riga","description":"Seasonal cooking","brand_tone":"warm"}).json()
    payload = {"restaurant_id":restaurant["id"],"name":"Spring weekday visits","objective":"Increase weekday visits","target_audience":"Riga locals who enjoy seasonal food","budget":1200,"start_date":"2026-05-01","end_date":"2026-05-31"}
    created = client.post("/api/v1/campaigns", json=payload)
    assert created.status_code == 201
    body = created.json()
    assert body["mode"] == "mock" and body["provider"] == "mock"
    assert body["restaurant_name"] == "Milda Kitchen"
    assert body["qa_feedback"]["checks"]["human_fact_check_required"] is True
    assert body["run_id"]
    assert client.get(f"/api/v1/campaigns/{body['id']}").json()["agent_outputs"] == body["agent_outputs"]
    assert len(client.get("/api/v1/campaigns").json()) == 1


def test_campaign_edit_delete_refreshes_account_campaign_metrics():
    restaurant = client.post("/api/v1/restaurants", json={"name": "Editable Kitchen"}).json()
    original = {"restaurant_id": restaurant["id"], "name": "Original launch", "objective": "Introduce a seasonal dinner menu", "target_audience": "Nearby dinner guests", "budget": 800, "start_date": "2026-06-01", "end_date": "2026-06-30"}
    created = client.post("/api/v1/campaigns", json=original)
    assert created.status_code == 201

    revised = {**original, "name": "Revised launch", "budget": 1200}
    updated = client.put(f"/api/v1/campaigns/{created.json()['id']}", json=revised)
    assert updated.status_code == 200
    assert updated.json()["name"] == "Revised launch"
    assert updated.json()["budget"] == 1200
    assert updated.json()["status"] == "draft"
    assert updated.json()["agent_outputs"] == {}
    assert [item["name"] for item in client.get("/api/v1/campaigns").json()] == ["Revised launch"]
    assert client.get("/api/v1/dashboard/summary").json()["total_campaigns"] == 1

    deleted = client.delete(f"/api/v1/campaigns/{created.json()['id']}")
    assert deleted.status_code == 204
    assert client.get("/api/v1/campaigns").json() == []
    assert client.get("/api/v1/dashboard/summary").json()["total_campaigns"] == 0


def test_sqlite_foreign_keys_are_enabled_and_restaurant_delete_cascades_campaigns():
    from app.database import engine as application_engine
    with application_engine.connect() as connection:
        assert connection.exec_driver_sql("PRAGMA foreign_keys").scalar_one() == 1

    restaurant = client.post("/api/v1/restaurants", json={"name": "Cascade Kitchen"}).json()
    payload = {"restaurant_id": restaurant["id"], "name": "Cascade campaign", "objective": "Verify dependent campaign cleanup", "target_audience": "Nearby diners", "budget": 500, "start_date": "2026-06-01", "end_date": "2026-06-30"}
    created = client.post("/api/v1/campaigns", json=payload).json()
    assert client.delete(f"/api/v1/restaurants/{restaurant['id']}").status_code == 204
    with TestingSession() as db:
        assert db.get(Restaurant, restaurant["id"]) is None
        assert db.get(Campaign, created["id"]) is None


@pytest.mark.parametrize(("provider", "key_name"), [("gemini", "GEMINI_API_KEY"), ("openai", "OPENAI_API_KEY")])
def test_provider_configuration_failure_is_persisted_as_selected_live_provider(monkeypatch, provider, key_name):
    restaurant = client.post("/api/v1/restaurants", json={"name": f"{provider} Setup Kitchen"}).json()
    payload = {"restaurant_id": restaurant["id"], "name": f"{provider} setup failure", "objective": "Keep provider initialization truthful", "target_audience": "Nearby diners", "budget": 500, "start_date": "2026-06-01", "end_date": "2026-06-30"}
    monkeypatch.setenv("AI_PROVIDER", provider)
    monkeypatch.delenv(key_name, raising=False)
    failed = client.post("/api/v1/campaigns", json=payload)
    assert failed.status_code == 503
    detail = failed.json()["detail"]
    saved = client.get(f"/api/v1/campaigns/{detail['campaign_id']}").json()
    assert saved["status"] == "failed"
    assert saved["provider"] == provider
    assert saved["mode"] == "live"
    assert saved["workflow_progress"] == [{"agent": "Provider Configuration", "status": "failed", "error": saved["workflow_progress"][0]["error"]}]
    assert client.post(f"/api/v1/campaigns/{saved['id']}/retry?failed_agent_only=true").status_code == 409


def test_campaign_run_id_targets_exact_campaign_and_changes_on_retry():
    restaurant = client.post("/api/v1/restaurants", json={"name": "Run ID Kitchen"}).json()
    payload = {"restaurant_id": restaurant["id"], "name": "Same campaign name", "objective": "Distinguish repeated campaign runs", "target_audience": "Nearby diners", "budget": 500, "start_date": "2026-06-01", "end_date": "2026-06-30"}
    run_id = "cfd2eaf3-3a6d-4f13-8b51-84039cd322f4"
    first = client.post("/api/v1/campaigns", json=payload, headers={"X-Campaign-Run-Id": run_id}).json()
    second = client.post("/api/v1/campaigns", json=payload).json()
    assert first["run_id"] == run_id
    assert second["run_id"] != run_id
    assert client.get(f"/api/v1/campaigns/runs/{run_id}").json()["id"] == first["id"]
    assert client.get(f"/api/v1/campaigns/runs/{second['run_id']}").json()["id"] == second["id"]


def test_dashboard_metrics_are_database_derived():
    restaurant = client.post("/api/v1/restaurants", json={"name": "Dashboard Kitchen"}).json()
    payload = {"restaurant_id": restaurant["id"], "name": "Dashboard campaign", "objective": "Count database backed campaign metrics", "target_audience": "Nearby diners", "budget": 500, "start_date": "2026-06-01", "end_date": "2026-06-30"}
    client.post("/api/v1/campaigns", json=payload)
    summary = client.get("/api/v1/dashboard/summary").json()
    assert summary["total_restaurants"] == 1
    assert summary["total_campaigns"] == 1
    assert summary["campaigns_this_month"] == 1
    assert summary["active_campaigns"] == 0
    assert summary["awaiting_approval"] == 1
    assert summary["approval_rate"] is None
    assert summary["campaign_growth"] is None
    assert summary["activity"][0]["title"] == "Dashboard campaign"
    assert len(summary["campaign_activity"]) == 30
    assert sum(point["campaigns"] for point in summary["campaign_activity"]) == 1


def test_ai_provider_status_reports_configuration_without_exposing_credentials(monkeypatch):
    from app.agents.providers import provider_configuration

    monkeypatch.setenv("AI_PROVIDER", "gemini")
    monkeypatch.setenv("GEMINI_MODEL", "test-model")
    monkeypatch.setenv("GEMINI_API_KEY", "private-test-credential")
    configured = client.get("/api/v1/dashboard/ai-provider")
    assert configured.status_code == 200
    assert configured.json() == {
        "provider": "gemini", "mode": "live", "model": "test-model",
        "configured": True, "credential_required": True,
    }
    assert "private-test-credential" not in configured.text

    monkeypatch.delenv("GEMINI_API_KEY")
    missing = client.get("/api/v1/dashboard/ai-provider")
    assert missing.status_code == 200
    assert missing.json()["configured"] is False
    assert missing.json()["provider"] == "gemini"

    monkeypatch.setenv("AI_PROVIDER", "mock")
    mock_status = provider_configuration()
    assert mock_status["provider"] == "mock"
    assert mock_status["configured"] is True
    assert mock_status["credential_required"] is False

def test_campaign_rejects_missing_restaurant_and_bad_dates():
    payload = {"restaurant_id":999,"name":"Summer launch","objective":"Increase visits this summer","target_audience":"Local families","budget":2000,"start_date":"2026-06-01","end_date":"2026-05-01"}
    assert client.post("/api/v1/campaigns", json=payload).status_code == 422
    payload["end_date"] = "2026-06-30"
    assert client.post("/api/v1/campaigns", json=payload).status_code == 404

def test_campaign_failure_is_saved_and_retryable(monkeypatch):
    restaurant = client.post("/api/v1/restaurants", json={"name":"Retry Kitchen"}).json()
    payload = {"restaurant_id":restaurant["id"],"name":"Retry launch","objective":"Increase local visits","target_audience":"Nearby diners","budget":500,"start_date":"2026-06-01","end_date":"2026-06-30"}
    from app.api import campaigns as campaigns_api
    def fail(*args, **kwargs):
        raise CampaignRunError("SEO", "The AI provider timed out. Retry the campaign.", [{"agent":"SEO","status":"failed","error":"The AI provider timed out. Retry the campaign."}], {"Market Research":{"local_context":"partial"}}, "openai", "live")
    monkeypatch.setattr(campaigns_api, "run_campaign", fail)
    response = client.post("/api/v1/campaigns", json=payload)
    assert response.status_code == 502
    failure = response.json()["detail"]
    assert failure["failed_agent"] == "SEO"
    saved = client.get(f"/api/v1/campaigns/{failure['campaign_id']}").json()
    assert saved["status"] == "failed"
    assert saved["agent_outputs"]["Market Research"]["local_context"] == "partial"
    assert saved["workflow_progress"][0]["status"] == "failed"
    monkeypatch.setattr(campaigns_api, "run_campaign", run_campaign)
    retried = client.post(f"/api/v1/campaigns/{failure['campaign_id']}/retry")
    assert retried.status_code == 200
    assert retried.json()["status"] == "completed"
    assert retried.json()["provider"] == "mock"
    assert retried.json()["run_id"] != saved["run_id"]


def test_unexpected_campaign_exception_returns_safe_json_and_saves_failure(monkeypatch):
    from app.api import campaigns as campaigns_api

    restaurant = client.post("/api/v1/restaurants", json={"name": "Unexpected Error Kitchen"}).json()
    payload = {
        "restaurant_id": restaurant["id"], "name": "Unexpected error campaign",
        "objective": "Keep campaign failures readable", "target_audience": "Nearby diners",
        "budget": 500, "start_date": "2026-06-01", "end_date": "2026-06-30",
    }
    secret = "private-provider-key-do-not-return"

    def fail_unexpectedly(*_args, **_kwargs):
        raise KeyError(secret)

    monkeypatch.setattr(campaigns_api, "run_campaign", fail_unexpectedly)
    response = client.post("/api/v1/campaigns", json=payload)

    assert response.status_code == 502
    assert response.headers["content-type"].startswith("application/json")
    detail = response.json()["detail"]
    assert detail["code"] == "campaign_execution_failed"
    assert detail["failed_agent"] == "Campaign Execution"
    assert secret not in response.text
    saved = client.get(f"/api/v1/campaigns/{detail['campaign_id']}").json()
    assert saved["status"] == "failed"
    assert saved["workflow_progress"][0]["status"] == "failed"


def test_unhandled_backend_error_returns_json_without_exception_text():
    from fastapi.testclient import TestClient as IsolatedTestClient

    path = "/_test/unhandled-error-regression"

    def explode():
        raise RuntimeError("private-provider-key-do-not-return")

    app.add_api_route(path, explode, methods=["GET"])
    try:
        response = IsolatedTestClient(app, raise_server_exceptions=False).get(path)
    finally:
        app.router.routes[:] = [route for route in app.router.routes if getattr(route, "path", None) != path]

    assert response.status_code == 500
    assert response.headers["content-type"].startswith("application/json")
    assert response.json() == {"detail": {"code": "internal_error", "message": "An unexpected server error occurred."}}
    assert "private-provider-key-do-not-return" not in response.text


def test_retry_failed_agent_only_reruns_project_manager_after_saved_qa(monkeypatch):
    from app.agents import workflow
    restaurant = client.post("/api/v1/restaurants", json={"name": "Saved QA Kitchen"}).json()
    payload = {"restaurant_id": restaurant["id"], "name": "Manager recovery", "objective": "Recover campaign summary", "target_audience": "Nearby diners", "budget": 500, "start_date": "2026-06-01", "end_date": "2026-06-30"}
    completed = client.post("/api/v1/campaigns", json=payload).json()
    saved_outputs = dict(completed["agent_outputs"])
    saved_outputs.pop("Project Manager")
    with TestingSession() as db:
        row = db.get(Campaign, completed["id"])
        row.status = "failed"
        row.agent_outputs = saved_outputs
        row.workflow_progress = [*row.workflow_progress[:-1], {"agent": "Project Manager", "status": "failed", "error": "Summary step failed."}]
        row.run_started_at = None
        db.commit()

    class TrackingProvider:
        name = "mock"
        mode = "mock"
        calls = []
        def generate(self, agent, system_instructions, context):
            self.calls.append(agent)
            assert "Quality Assurance" in context["agent_outputs"]
            return MockProvider().generate(agent, system_instructions, context)
    provider = TrackingProvider()
    monkeypatch.setattr(workflow, "get_provider", lambda: provider)

    retried = client.post(f"/api/v1/campaigns/{completed['id']}/retry?failed_agent_only=true")

    assert retried.status_code == 200
    assert retried.json()["status"] == "completed"
    assert provider.calls == ["Project Manager"]
    for name, output in saved_outputs.items():
        assert retried.json()["agent_outputs"][name] == output


def test_retry_claim_blocks_active_duplicate_and_completed_retry_is_idempotent(monkeypatch):
    from app.api import campaigns as campaigns_api
    restaurant = client.post("/api/v1/restaurants", json={"name": "Idempotent Kitchen"}).json()
    payload = {"restaurant_id": restaurant["id"], "name": "Idempotent campaign", "objective": "Avoid duplicate workflow work", "target_audience": "Nearby diners", "budget": 500, "start_date": "2026-06-01", "end_date": "2026-06-30"}
    completed = client.post("/api/v1/campaigns", json=payload).json()
    with TestingSession() as db:
        row = db.get(Campaign, completed["id"])
        row.status = "running"
        row.run_started_at = datetime.now(timezone.utc)
        db.commit()
    monkeypatch.setattr(campaigns_api, "run_campaign", lambda *args, **kwargs: pytest.fail("An active campaign must not be run twice."))

    duplicate = client.post(f"/api/v1/campaigns/{completed['id']}/retry")
    assert duplicate.status_code == 409

    with TestingSession() as db:
        row = db.get(Campaign, completed["id"])
        row.status = "completed"
        row.run_started_at = None
        db.commit()
    repeated = client.post(f"/api/v1/campaigns/{completed['id']}/retry")
    assert repeated.status_code == 200
    assert repeated.json()["status"] == "completed"


def test_retry_recovers_stale_running_campaign_from_checkpoints(monkeypatch):
    from app.agents import workflow
    restaurant = client.post("/api/v1/restaurants", json={"name": "Restart Kitchen"}).json()
    payload = {"restaurant_id": restaurant["id"], "name": "Restart recovery", "objective": "Resume after server restart", "target_audience": "Nearby diners", "budget": 500, "start_date": "2026-06-01", "end_date": "2026-06-30"}
    completed = client.post("/api/v1/campaigns", json=payload).json()
    saved_outputs = {name: completed["agent_outputs"][name] for name in SPECIALIST_ORDER[:2]}
    class TrackingProvider:
        name = "mock"
        mode = "mock"
        calls = []
        def generate(self, agent, system_instructions, context):
            self.calls.append(agent)
            return MockProvider().generate(agent, system_instructions, context)
    provider = TrackingProvider()
    monkeypatch.setattr(workflow, "get_provider", lambda: provider)
    with TestingSession() as db:
        row = db.get(Campaign, completed["id"])
        row.status = "running"
        row.run_started_at = datetime.now(timezone.utc) - timedelta(minutes=16)
        row.agent_outputs = saved_outputs
        row.workflow_progress = [
            {"agent": "Project Manager", "status": "completed"},
            {"agent": SPECIALIST_ORDER[0], "status": "completed"},
            {"agent": SPECIALIST_ORDER[1], "status": "completed"},
            {"agent": SPECIALIST_ORDER[2], "status": "running"},
        ]
        db.commit()

    recovered = client.post(f"/api/v1/campaigns/{completed['id']}/retry")

    assert recovered.status_code == 200
    assert recovered.json()["status"] == "completed"
    assert provider.calls == [*SPECIALIST_ORDER[2:], "Quality Assurance", "Project Manager"]
    for name, output in saved_outputs.items():
        assert recovered.json()["agent_outputs"][name] == output


def _login_workforce_owner():
    response = client.post("/api/v1/auth/login", json={"email": "suite@example.com", "password": "suite-test-password-123"})
    assert response.status_code == 200, response.text


def _invite_and_activate_employee(restaurant_id, email, full_name, *, role="employee", branch_id=None):
    invited = client.post("/api/v1/workforce/employees", params={"restaurant_id": restaurant_id}, json={
        "full_name": full_name, "email": email, "job_title": "Marketing", "role": role,
        "branch_id": branch_id,
    })
    assert invited.status_code == 201, invited.text
    token = invited.json()["invitation_token"]

    registered = client.post("/api/v1/auth/register", json={"email": email, "password": "employee-test-password-123"})
    assert registered.status_code == 201, registered.text
    accepted = client.post("/api/v1/workforce/invitations/accept", json={"token": token})
    assert accepted.status_code == 200, accepted.text
    employee_id = accepted.json()["id"]
    _login_workforce_owner()
    return employee_id, token


def test_employee_invitation_creates_shared_login_and_scopes_assigned_tasks():
    from fastapi.testclient import TestClient

    restaurant = client.post("/api/v1/restaurants", json={"name": "Employee Login Kitchen"}).json()
    other_restaurant = client.post("/api/v1/restaurants", json={"name": "Unrelated Kitchen"}).json()
    invited = client.post("/api/v1/workforce/employees", params={"restaurant_id": restaurant["id"]}, json={
        "full_name": "Employee Login", "email": "employee-login@example.com", "role": "employee",
    })
    assert invited.status_code == 201, invited.text
    token = invited.json()["invitation_token"]

    client.post("/api/v1/auth/logout")
    accepted = client.post("/api/v1/workforce/invitations/accept", json={
        "token": token, "password": "employee-login-password-123",
    })
    assert accepted.status_code == 200, accepted.text
    employee_id = accepted.json()["id"]
    assert accepted.json()["user_id"] is not None
    assert client.get("/api/v1/auth/me").json()["email"] == "employee-login@example.com"
    assert client.post("/api/v1/workforce/invitations/accept", json={"token": token}).status_code == 400
    assert [row["id"] for row in client.get("/api/v1/restaurants").json()] == [restaurant["id"]]

    client.post("/api/v1/auth/logout")
    assert client.post("/api/v1/auth/login", json={
        "email": "employee-login@example.com", "password": "employee-login-password-123",
    }).status_code == 200
    _login_workforce_owner()
    other_employee_id, _ = _invite_and_activate_employee(restaurant["id"], "second-employee@example.com", "Second Employee")
    _invite_and_activate_employee(
        restaurant["id"], "department-manager@example.com", "Department Manager", role="department_manager",
    )
    owner_context = client.get(f"/api/v1/workforce/context?restaurant_id={restaurant['id']}").json()
    assert owner_context["role"] == "business_owner"
    assert {"tasks.create", "tasks.assign", "tasks.view"}.issubset(owner_context["permissions"])
    assigned = client.post("/api/v1/workforce/tasks", json={
        "restaurant_id": restaurant["id"], "employee_id": employee_id, "title": "Assigned task",
    }).json()
    other_employee_task = client.post("/api/v1/workforce/tasks", json={
        "restaurant_id": restaurant["id"], "employee_id": other_employee_id, "title": "Another employee task",
    }).json()
    unassigned = client.post("/api/v1/workforce/tasks", json={
        "restaurant_id": restaurant["id"], "title": "Other employee task",
    }).json()
    foreign = client.post("/api/v1/workforce/tasks", json={
        "restaurant_id": other_restaurant["id"], "title": "Foreign restaurant task",
    }).json()

    manager_client = TestClient(app, headers={"Origin": "http://localhost:3000"})
    manager_login = manager_client.post("/api/v1/auth/login", json={
        "email": "department-manager@example.com", "password": "employee-test-password-123",
    })
    assert manager_login.status_code == 200, manager_login.text
    manager_context = manager_client.get(f"/api/v1/workforce/context?restaurant_id={restaurant['id']}").json()
    assert manager_context["role"] == "department_manager"
    assert {"tasks.create", "tasks.assign", "tasks.view", "tasks.update"}.issubset(manager_context["permissions"])
    manager_assigned = manager_client.post("/api/v1/workforce/tasks", json={
        "restaurant_id": restaurant["id"], "employee_id": employee_id, "title": "Manager-assigned task",
    })
    assert manager_assigned.status_code == 201, manager_assigned.text

    client.post("/api/v1/auth/logout")
    employee_login = client.post("/api/v1/auth/login", json={
        "email": "employee-login@example.com", "password": "employee-login-password-123",
    })
    assert employee_login.status_code == 200, employee_login.text
    employee_context = client.get(f"/api/v1/workforce/context?restaurant_id={restaurant['id']}").json()
    assert employee_context["role"] == "employee"
    assert {"tasks.view", "tasks.update"}.issubset(employee_context["permissions"])
    assert not {"tasks.create", "tasks.assign", "employees.view", "agents.view"} & set(employee_context["permissions"])
    assert client.get(f"/api/v1/workforce/employees?restaurant_id={restaurant['id']}").status_code == 403
    assert client.get(f"/api/v1/workforce/agents?restaurant_id={restaurant['id']}").status_code == 403
    visible = client.get(f"/api/v1/workforce/tasks?restaurant_id={restaurant['id']}")
    assert visible.status_code == 200
    visible_ids = {row["id"] for row in visible.json()}
    assert visible_ids == {assigned["id"], manager_assigned.json()["id"]}
    assert client.get(f"/api/v1/workforce/tasks/{assigned['id']}").status_code == 200
    status_update = client.patch(f"/api/v1/workforce/tasks/{assigned['id']}", json={"status": "in_progress"})
    assert status_update.status_code == 200, status_update.text
    assert status_update.json()["status"] == "in_progress"
    assert client.get(f"/api/v1/workforce/tasks/{other_employee_task['id']}").status_code == 404
    assert client.patch(f"/api/v1/workforce/tasks/{other_employee_task['id']}", json={"status": "in_progress"}).status_code == 404
    assert client.patch(f"/api/v1/workforce/tasks/{unassigned['id']}", json={"status": "in_progress"}).status_code == 404
    assert client.patch(f"/api/v1/workforce/tasks/{foreign['id']}", json={"status": "in_progress"}).status_code == 404
    assert client.get(f"/api/v1/workforce/tasks?restaurant_id={other_restaurant['id']}").status_code == 404
    assert client.get(f"/api/v1/workforce/tasks/{foreign['id']}").status_code == 404
    assert client.get(f"/api/v1/workforce/context?restaurant_id={other_restaurant['id']}").status_code == 404


def test_workforce_activity_requires_permission_and_loads_for_department_manager():
    from fastapi.testclient import TestClient

    restaurant = client.post("/api/v1/restaurants", json={"name": "Activity Permission Kitchen"}).json()
    _invite_and_activate_employee(restaurant["id"], "activity-employee@example.com", "Activity Employee")
    _invite_and_activate_employee(
        restaurant["id"], "activity-manager@example.com", "Activity Manager", role="department_manager",
    )
    activity_path = f"/api/v1/workforce/activity?restaurant_id={restaurant['id']}&limit=30"

    owner_activity = client.get(activity_path)
    assert owner_activity.status_code == 200, owner_activity.text

    manager_client = TestClient(app, headers={"Origin": "http://localhost:3000"})
    manager_login = manager_client.post("/api/v1/auth/login", json={
        "email": "activity-manager@example.com", "password": "employee-test-password-123",
    })
    assert manager_login.status_code == 200, manager_login.text
    manager_context = manager_client.get(
        f"/api/v1/workforce/context?restaurant_id={restaurant['id']}"
    ).json()
    assert manager_context["role"] == "department_manager"
    assert "activity.view" in manager_context["permissions"]
    assert manager_client.get(activity_path).status_code == 200

    employee_client = TestClient(app, headers={"Origin": "http://localhost:3000"})
    employee_login = employee_client.post("/api/v1/auth/login", json={
        "email": "activity-employee@example.com", "password": "employee-test-password-123",
    })
    assert employee_login.status_code == 200, employee_login.text
    employee_context = employee_client.get(
        f"/api/v1/workforce/context?restaurant_id={restaurant['id']}"
    ).json()
    assert employee_context["role"] == "employee"
    assert "activity.view" not in employee_context["permissions"]
    denied = employee_client.get(activity_path)
    assert denied.status_code == 403
    assert denied.json()["detail"] == "You do not have permission to perform this action"


def test_employee_invitation_reuses_existing_user_account():
    restaurant = client.post("/api/v1/restaurants", json={"name": "Existing Account Kitchen"}).json()
    invited = client.post("/api/v1/workforce/employees", params={"restaurant_id": restaurant["id"]}, json={
        "full_name": "Existing Account", "email": "existing-employee@example.com",
    }).json()
    registered = client.post("/api/v1/auth/register", json={
        "email": "existing-employee@example.com", "password": "existing-employee-password-123",
    })
    assert registered.status_code == 201
    client.post("/api/v1/auth/logout")

    rejected = client.post("/api/v1/workforce/invitations/accept", json={
        "token": invited["invitation_token"], "password": "incorrect-existing-password",
    })
    assert rejected.status_code == 401
    accepted = client.post("/api/v1/workforce/invitations/accept", json={
        "token": invited["invitation_token"], "password": "existing-employee-password-123",
    })
    assert accepted.status_code == 200, accepted.text
    assert accepted.json()["user_id"] == registered.json()["id"]
    from sqlalchemy import func
    from app.models.user import User
    with TestingSession() as db:
        assert db.scalar(select(func.count()).select_from(User).where(User.email == "existing-employee@example.com")) == 1


def test_password_reset_uses_one_time_token_revokes_sessions_and_allows_login(monkeypatch):
    import app.api.auth as auth_api
    delivered = {}

    def fake_delivery(email, token):
        delivered.update(email=email, token=token)
        return True

    monkeypatch.setattr(auth_api, "send_password_reset_email", fake_delivery)
    requested = client.post("/api/v1/auth/password-reset/request", json={"email": "suite@example.com"})
    assert requested.status_code == 202
    assert requested.json()["message"].startswith("If an account exists")
    assert delivered["email"] == "suite@example.com"
    assert delivered["token"] not in requested.text

    changed = client.post("/api/v1/auth/password-reset/complete", json={
        "token": delivered["token"], "new_password": "suite-reset-password-123",
    })
    assert changed.status_code == 204
    assert client.get("/api/v1/auth/me").status_code == 401
    assert client.post("/api/v1/auth/login", json={
        "email": "suite@example.com", "password": "suite-test-password-123",
    }).status_code == 401
    assert client.post("/api/v1/auth/login", json={
        "email": "suite@example.com", "password": "suite-reset-password-123",
    }).status_code == 200
    replay = client.post("/api/v1/auth/password-reset/complete", json={
        "token": delivered["token"], "new_password": "another-reset-password-123",
    })
    assert replay.status_code == 400


def test_workforce_invitation_branch_scope_and_restaurant_isolation():
    restaurant = client.post("/api/v1/restaurants", json={"name": "Workforce Cafe"}).json()
    branch = client.post("/api/v1/workforce/branches", params={"restaurant_id": restaurant["id"]},
                         json={"name": "Downtown", "address": "10 Main Street"})
    assert branch.status_code == 201
    second_branch = client.post("/api/v1/workforce/branches", params={"restaurant_id": restaurant["id"]},
                                json={"name": "Harbor", "address": "2 Quay Road"})
    assert second_branch.status_code == 201
    employee_id, invitation_token = _invite_and_activate_employee(
        restaurant["id"], "staff-workforce@example.com", "Sam Staff", branch_id=branch.json()["id"])
    assert invitation_token
    listed = client.get(f"/api/v1/workforce/employees?restaurant_id={restaurant['id']}")
    assert listed.status_code == 200
    assert listed.json()[0]["id"] == employee_id
    assert listed.json()[0]["branch_name"] == "Downtown"
    assert "invitation_token" not in listed.text

    other_restaurant = client.post("/api/v1/restaurants", json={"name": "Other Workforce Cafe"}).json()
    client.post("/api/v1/auth/login", json={"email": "staff-workforce@example.com", "password": "employee-test-password-123"})
    assert client.get("/api/v1/restaurants").json()[0]["id"] == restaurant["id"]
    assert client.get(f"/api/v1/workforce/context?restaurant_id={restaurant['id']}").json()["role"] == "employee"
    assert client.get(f"/api/v1/workforce/employees?restaurant_id={restaurant['id']}").status_code == 403
    assert [row["id"] for row in client.get(f"/api/v1/workforce/branches?restaurant_id={restaurant['id']}").json()] == [branch.json()["id"]]
    assert client.get(f"/api/v1/workforce/employees?restaurant_id={other_restaurant['id']}").status_code == 404
    assert client.get(f"/api/v1/workforce/branches?restaurant_id={other_restaurant['id']}").status_code == 404
    _login_workforce_owner()


def test_agent_employee_assignments_are_many_to_many_and_primary_is_unique():
    restaurant = client.post("/api/v1/restaurants", json={"name": "Assignment Cafe"}).json()
    employee_a, _ = _invite_and_activate_employee(restaurant["id"], "agent-a@example.com", "Alex A")
    employee_b, _ = _invite_and_activate_employee(restaurant["id"], "agent-b@example.com", "Blair B")

    marketing = client.put(f"/api/v1/workforce/agents/marketing-strategist/assignments?restaurant_id={restaurant['id']}",
        json={"employee_ids": [employee_a, employee_b], "primary_employee_id": employee_a})
    content = client.put(f"/api/v1/workforce/agents/content-creator/assignments?restaurant_id={restaurant['id']}",
        json={"employee_ids": [employee_a, employee_b], "primary_employee_id": employee_b})
    assert marketing.status_code == content.status_code == 200
    agents = client.get(f"/api/v1/workforce/agents?restaurant_id={restaurant['id']}").json()
    by_slug = {row["slug"]: row for row in agents}
    assert {row["id"] for row in by_slug["marketing-strategist"]["assigned_employees"]} == {employee_a, employee_b}
    assert by_slug["marketing-strategist"]["primary_employee_id"] == employee_a
    assert by_slug["content-creator"]["primary_employee_id"] == employee_b

    employees = client.get(f"/api/v1/workforce/employees?restaurant_id={restaurant['id']}").json()
    assert {row["id"] for row in employees[0]["assigned_agents"]} == {
        by_slug["marketing-strategist"]["id"], by_slug["content-creator"]["id"]}

    other_restaurant = client.post("/api/v1/restaurants", json={"name": "Other Assignment Cafe"}).json()
    foreign_employee, _ = _invite_and_activate_employee(other_restaurant["id"], "foreign-agent@example.com", "Foreign Employee")
    cross_assignment = client.put(f"/api/v1/workforce/agents/seo-specialist/assignments?restaurant_id={restaurant['id']}",
        json={"employee_ids": [foreign_employee], "primary_employee_id": foreign_employee})
    cross_task = client.post("/api/v1/workforce/tasks", json={"restaurant_id": restaurant["id"],
        "employee_id": foreign_employee, "title": "Cross restaurant assignment"})
    assert cross_assignment.status_code == 404
    assert cross_task.status_code == 404


def test_workforce_task_agent_execution_requires_human_approval_and_records_history():
    restaurant = client.post("/api/v1/restaurants", json={"name": "Task Review Cafe", "location": "Riga"}).json()
    employee_id, _ = _invite_and_activate_employee(restaurant["id"], "reviewer@example.com", "Riley Reviewer")
    created = client.post("/api/v1/workforce/tasks", json={
        "restaurant_id": restaurant["id"], "agent_slug": "content-creator", "employee_id": employee_id,
        "title": "Draft a seasonal menu post", "description": "Create a factual draft based on the supplied brief.",
        "action_type": "work", "priority": "high",
    })
    assert created.status_code == 201, created.text
    task = created.json()
    assert task["requires_approval"] is True
    assert client.patch(f"/api/v1/workforce/tasks/{task['id']}", json={"status": "completed"}).status_code == 409

    run = client.post(f"/api/v1/workforce/tasks/{task['id']}/run-agent")
    assert run.status_code == 200, run.text
    assert run.json()["execution"]["status"] == "completed"
    assert run.json()["task"]["status"] == "in_review"

    client.post("/api/v1/auth/login", json={"email": "reviewer@example.com", "password": "employee-test-password-123"})
    assert client.post(f"/api/v1/workforce/tasks/{task['id']}/approval", json={"decision": "approved"}).status_code == 403
    direct_run = client.post("/api/v1/agents/content-creator/execute", json={"restaurant_id": restaurant["id"], "inputs": {"brief": "bypass check"}})
    assert direct_run.status_code == 403
    direct_workflow = client.post("/api/v1/agents/workflow", json={"restaurant_id": restaurant["id"], "inputs": {}})
    assert direct_workflow.status_code == 403
    async_workflow = client.post("/api/v1/agents/workflow/async", json={"restaurant_id": restaurant["id"], "inputs": {}})
    assert async_workflow.status_code == 403
    comment = client.post(f"/api/v1/workforce/tasks/{task['id']}/comments", json={"body": "I have reviewed the draft."})
    assert comment.status_code == 201
    _login_workforce_owner()

    decision = client.post(f"/api/v1/workforce/tasks/{task['id']}/approval", json={
        "decision": "changes_requested", "notes": "Please tighten the claim and resubmit."})
    assert decision.status_code == 200, decision.text
    assert decision.json()["task"]["status"] == "in_progress"
    assert client.patch(f"/api/v1/workforce/tasks/{task['id']}", json={"status": "in_review"}).status_code == 200
    approved = client.post(f"/api/v1/workforce/tasks/{task['id']}/approval", json={"decision": "approved", "notes": "Reviewed."})
    assert approved.status_code == 200
    assert approved.json()["task"]["status"] == "completed"
    assert approved.json()["task"]["completed_at"]

    from app.models.restaurant import AgentExecution
    with TestingSession() as db:
        execution = db.scalar(select(AgentExecution).where(AgentExecution.task_id == task["id"]))
        assert execution is not None and execution.status == "completed"
    detail = client.get(f"/api/v1/workforce/tasks/{task['id']}").json()
    assert [item["decision"] for item in detail["approvals"]] == ["changes_requested", "approved"]
    assert any(item["author_agent_id"] for item in detail["comments"])
    assert any(item["author_employee_id"] for item in detail["comments"])
    activity = client.get(f"/api/v1/workforce/activity?restaurant_id={restaurant['id']}").json()
    assert any(item["action"] == "approval_approved" for item in activity)


def test_employee_cannot_reassign_or_bypass_approval_for_protected_task():
    restaurant = client.post("/api/v1/restaurants", json={"name": "Protected Task Cafe"}).json()
    employee_id, _ = _invite_and_activate_employee(restaurant["id"], "protected@example.com", "Pat Protected")
    task = client.post("/api/v1/workforce/tasks", json={
        "restaurant_id": restaurant["id"], "employee_id": employee_id, "title": "Publish campaign post",
        "action_type": "publish_social_post", "description": "Create a post and request review.",
    }).json()
    assert task["requires_approval"] is True
    client.post("/api/v1/auth/login", json={"email": "protected@example.com", "password": "employee-test-password-123"})
    assert client.patch(f"/api/v1/workforce/tasks/{task['id']}", json={"employee_id": None}).status_code == 403
    assert client.patch(f"/api/v1/workforce/tasks/{task['id']}", json={"status": "completed"}).status_code == 409
    assert client.post(f"/api/v1/workforce/tasks/{task['id']}/approval", json={"decision": "approved"}).status_code == 403
    _login_workforce_owner()


def test_restaurant_admin_role_and_tenant_scoped_permissions():
    first = client.post("/api/v1/restaurants", json={"name": "Admin Workspace One"}).json()
    second = client.post("/api/v1/restaurants", json={"name": "Admin Workspace Two"}).json()
    invitation = client.post("/api/v1/workforce/employees", params={"restaurant_id": first["id"]}, json={
        "full_name": "Restaurant Admin", "email": "restaurant-admin@example.com", "role": "restaurant_admin",
    })
    assert invitation.status_code == 201, invitation.text
    token = invitation.json()["invitation_token"]
    admin_membership_id = invitation.json()["id"]
    client.post("/api/v1/auth/logout")
    accepted = client.post("/api/v1/workforce/invitations/accept", json={
        "token": token, "password": "restaurant-admin-password-123",
    })
    assert accepted.status_code == 200, accepted.text
    assert client.get("/api/v1/auth/me").json()["role"] == "RESTAURANT_ADMIN"
    assert [row["id"] for row in client.get("/api/v1/restaurants").json()] == [first["id"]]
    assert client.get(f"/api/v1/restaurants/{first['id']}").status_code == 200
    assert client.get(f"/api/v1/restaurants/{second['id']}").status_code == 404
    assert client.get(f"/api/v1/restaurants/{first['id']}/menu").status_code == 200
    escalation = client.patch(f"/api/v1/workforce/employees/{admin_membership_id}", json={"role": "restaurant_admin"})
    assert escalation.status_code == 403
    admin_invite = client.post("/api/v1/workforce/employees", params={"restaurant_id": first["id"]}, json={
        "full_name": "Escalated Admin", "email": "escalated-admin@example.com", "role": "restaurant_admin",
    })
    assert admin_invite.status_code == 403
    assert client.get(f"/api/v1/workforce/context?restaurant_id={second['id']}").status_code == 404


def test_super_admin_bootstrap_platform_access_and_account_deactivation(monkeypatch):
    from fastapi.testclient import TestClient
    monkeypatch.setenv("SUPER_ADMIN_EMAIL", "suite@example.com")
    monkeypatch.setenv("SUPER_ADMIN_BOOTSTRAP_TOKEN", "a-very-long-platform-bootstrap-secret-token")
    denied = client.post("/api/v1/auth/super-admin/bootstrap", json={"bootstrap_token": "incorrect-bootstrap-token-value-123456"})
    assert denied.status_code == 403
    elevated = client.post("/api/v1/auth/super-admin/bootstrap", json={"bootstrap_token": "a-very-long-platform-bootstrap-secret-token"})
    assert elevated.status_code == 204
    assert client.get("/api/v1/auth/me").json()["role"] == "SUPER_ADMIN"
    assert client.get("/api/v1/platform/overview").status_code == 200

    target_email = "deactivate-me@example.com"
    target = User(email=target_email, password_hash=hash_password("deactivate-user-password-123"), email_verified=True)
    with TestingSession() as db:
        db.add(target); db.commit(); db.refresh(target); target_id = target.id
    other_client = TestClient(app, headers={"Origin": "http://localhost:3000"})
    login = other_client.post("/api/v1/auth/login", json={"email": target_email, "password": "deactivate-user-password-123"})
    assert login.status_code == 200
    disabled = client.patch(f"/api/v1/platform/users/{target_id}/status", json={"is_active": False})
    assert disabled.status_code == 200 and disabled.json()["is_active"] is False
    assert other_client.get("/api/v1/auth/me").status_code == 401
    assert other_client.post("/api/v1/auth/login", json={"email": target_email, "password": "deactivate-user-password-123"}).status_code == 401
    admin_id = client.get("/api/v1/auth/me").json()["id"]
    assert client.patch(f"/api/v1/platform/users/{admin_id}/status", json={"is_active": False}).status_code == 409


def test_email_verification_is_one_time_and_production_registration_requires_it(monkeypatch):
    import app.api.auth as auth_api
    delivered = {}
    monkeypatch.setenv("APP_ENV", "production")
    monkeypatch.setenv("JWT_SECRET_KEY", "test-production-secret-long-enough-for-verification")
    monkeypatch.setattr(auth_api, "send_email_verification", lambda email, token: delivered.update(email=email, token=token) or True)
    registered = client.post("/api/v1/auth/register", json={
        "full_name": "New Owner", "email": "new-owner@example.com", "password": "new-owner-password-123",
    })
    assert registered.status_code == 202
    assert "token" not in registered.text
    assert delivered["email"] == "new-owner@example.com"
    assert client.post("/api/v1/auth/login", json={"email": delivered["email"], "password": "new-owner-password-123"}).status_code == 403
    with TestingSession() as db:
        from app.models.user import UserEmailVerification
        record = db.get(UserEmailVerification, hashlib.sha256(delivered["token"].encode()).hexdigest())
        assert record is not None
        expiry = record.expires_at.replace(tzinfo=timezone.utc) if record.expires_at.tzinfo is None else record.expires_at
        assert expiry > datetime.now(timezone.utc)
    verified = client.post("/api/v1/auth/email-verification/complete", json={"token": delivered["token"]})
    assert verified.status_code == 200, verified.text
    assert verified.json()["role"] == "RESTAURANT_OWNER"
    assert client.post("/api/v1/auth/email-verification/complete", json={"token": delivered["token"]}).status_code == 400


def test_pending_invitation_can_be_resent_and_old_token_is_invalidated():
    restaurant = client.post("/api/v1/restaurants", json={"name": "Resend Invite Kitchen"}).json()
    first = client.post("/api/v1/workforce/employees", params={"restaurant_id": restaurant["id"]}, json={
        "full_name": "Pending Employee", "email": "pending-employee@example.com",
    })
    assert first.status_code == 201
    resent = client.post(f"/api/v1/workforce/employees/{first.json()['id']}/resend-invitation")
    assert resent.status_code == 200
    assert resent.json()["invitation_token"] != first.json()["invitation_token"]
    assert client.post("/api/v1/workforce/invitations/accept", json={
        "token": first.json()["invitation_token"], "password": "pending-employee-password-123",
    }).status_code == 400
    accepted = client.post("/api/v1/workforce/invitations/accept", json={
        "token": resent.json()["invitation_token"], "password": "pending-employee-password-123",
    })
    assert accepted.status_code == 200
    assert accepted.json()["status"] == "active"


def test_super_admin_can_transfer_restaurant_owner_with_audit_and_tenant_isolation(monkeypatch):
    monkeypatch.setenv("SUPER_ADMIN_EMAIL", "suite@example.com")
    monkeypatch.setenv("SUPER_ADMIN_BOOTSTRAP_TOKEN", "a-very-long-platform-bootstrap-secret-token")
    assert client.post("/api/v1/auth/super-admin/bootstrap", json={
        "bootstrap_token": "a-very-long-platform-bootstrap-secret-token",
    }).status_code == 204
    previous_owner_email = "previous-owner-transfer@example.com"
    new_owner_email = "new-owner-transfer@example.com"
    previous_owner = User(email=previous_owner_email, password_hash=hash_password("previous-owner-password-123"),
                          full_name="Previous Owner", is_active=True, email_verified=True)
    new_owner = User(email=new_owner_email, password_hash=hash_password("new-owner-password-123"),
                     full_name="New Owner", is_active=True, email_verified=True)
    with TestingSession() as db:
        db.add_all([previous_owner, new_owner]); db.commit(); db.refresh(new_owner); new_owner_id = new_owner.id

    previous_owner_client = TestClient(app, headers={"Origin": "http://localhost:3000"})
    previous_login = previous_owner_client.post("/api/v1/auth/login", json={
        "email": previous_owner_email, "password": "previous-owner-password-123",
    })
    assert previous_login.status_code == 200
    restaurant = previous_owner_client.post("/api/v1/restaurants", json={"name": "Ownership Transfer Cafe"}).json()

    transferred = client.patch(f"/api/v1/platform/restaurants/{restaurant['id']}/owner", json={
        "owner_user_id": new_owner_id,
    })
    assert transferred.status_code == 200, transferred.text
    assert transferred.json()["owner_user_id"] == new_owner_id
    assert transferred.json()["owner_email"] == new_owner_email

    new_owner_client = TestClient(app, headers={"Origin": "http://localhost:3000"})
    signed_in = new_owner_client.post("/api/v1/auth/login", json={
        "email": new_owner_email, "password": "new-owner-password-123",
    })
    assert signed_in.status_code == 200
    assert signed_in.json()["role"] == "RESTAURANT_OWNER"
    assert [row["id"] for row in new_owner_client.get("/api/v1/restaurants").json()] == [restaurant["id"]]
    assert client.get("/api/v1/platform/activity").json()[0]["action"] == "owner_transferred"
    assert previous_owner_client.get("/api/v1/restaurants").json() == []
    assert previous_owner_client.get(f"/api/v1/restaurants/{restaurant['id']}").status_code == 404


def test_limited_restaurant_admin_cannot_grant_extra_permissions_and_owner_can_reassign_tasks():
    restaurant = client.post("/api/v1/restaurants", json={"name": "Limited Admin Cafe"}).json()
    employee_id, _ = _invite_and_activate_employee(restaurant["id"], "limited-staff@example.com", "Limited Staff")
    allowed = ["employees.manage", "employees.view", "tasks.create", "tasks.view", "tasks.update", "tasks.comment"]
    invite = client.post(f"/api/v1/workforce/employees?restaurant_id={restaurant['id']}", json={
        "full_name": "Limited Admin", "email": "limited-admin@example.com", "role": "restaurant_admin",
        "permissions": allowed,
    })
    assert invite.status_code == 201, invite.text
    admin_client = TestClient(app, headers={"Origin": "http://localhost:3000"})
    accepted = admin_client.post("/api/v1/workforce/invitations/accept", json={
        "token": invite.json()["invitation_token"], "password": "limited-admin-password-123",
    })
    assert accepted.status_code == 200
    admin_membership_id = invite.json()["id"]

    escalation = admin_client.patch(f"/api/v1/workforce/employees/{admin_membership_id}", json={
        "permissions": [*allowed, "social.publish"],
    })
    assert escalation.status_code == 403
    overgrant = admin_client.post(f"/api/v1/workforce/employees?restaurant_id={restaurant['id']}", json={
        "full_name": "Over Granted Manager", "email": "over-granted@example.com", "role": "department_manager",
        "permissions": ["tasks.review"],
    })
    assert overgrant.status_code == 403
    assignment_denied = admin_client.post("/api/v1/workforce/tasks", json={
        "restaurant_id": restaurant["id"], "employee_id": employee_id, "title": "Unauthorized assignment",
    })
    assert assignment_denied.status_code == 403
    unassigned_task = admin_client.post("/api/v1/workforce/tasks", json={
        "restaurant_id": restaurant["id"], "title": "Task awaiting an assignee",
    })
    assert unassigned_task.status_code == 201, unassigned_task.text

    _login_workforce_owner()
    reassigned = client.patch(f"/api/v1/workforce/tasks/{unassigned_task.json()['id']}", json={
        "employee_id": employee_id,
    })
    assert reassigned.status_code == 200, reassigned.text
    assert reassigned.json()["employee_id"] == employee_id


def test_branch_member_cannot_fetch_foreign_branch_execution_or_unscoped_workflow():
    from app.models.restaurant import AgentExecution
    from app.models.workforce import WorkforceTask

    restaurant = client.post("/api/v1/restaurants", json={"name": "Branch Execution Cafe"}).json()
    branch_one = client.post(f"/api/v1/workforce/branches?restaurant_id={restaurant['id']}", json={"name": "North"}).json()
    branch_two = client.post(f"/api/v1/workforce/branches?restaurant_id={restaurant['id']}", json={"name": "South"}).json()
    invited = client.post(f"/api/v1/workforce/employees?restaurant_id={restaurant['id']}", json={
        "full_name": "North Manager", "email": "north-manager@example.com", "role": "department_manager",
        "branch_id": branch_one["id"], "permissions": ["agents.view", "branches.view", "tasks.view", "tasks.update"],
    })
    assert invited.status_code == 201, invited.text
    owner_id = client.get("/api/v1/auth/me").json()["id"]
    workflow_id = "00000000-0000-4000-8000-000000000019"
    with TestingSession() as db:
        task = WorkforceTask(restaurant_id=restaurant["id"], branch_id=branch_two["id"], created_by_user_id=owner_id,
            title="South branch task", description="", action_type="work", priority="normal", status="pending", requires_approval=False)
        db.add(task); db.flush()
        execution = AgentExecution(owner_user_id=owner_id, restaurant_id=restaurant["id"], task_id=task.id,
            agent_name="Content Creator", status="completed", provider="mock", mode="mock",
            input_data={}, output_data={"caption": "private south branch output"}, workflow_id=workflow_id)
        marker = AgentExecution(owner_user_id=owner_id, restaurant_id=restaurant["id"], task_id=None,
            agent_name="Workflow Coordinator", status="completed", provider="mock", mode="mock",
            input_data={}, output_data={"status": "completed"}, workflow_id=workflow_id)
        db.add_all([execution, marker]); db.commit(); execution_id = execution.id

    manager_client = TestClient(app, headers={"Origin": "http://localhost:3000"})
    accepted = manager_client.post("/api/v1/workforce/invitations/accept", json={
        "token": invited.json()["invitation_token"], "password": "north-manager-password-123",
    })
    assert accepted.status_code == 200
    assert manager_client.get(f"/api/v1/agents/executions/{execution_id}").status_code == 404
    listed = manager_client.get(f"/api/v1/agents/executions?restaurant_id={restaurant['id']}")
    assert listed.status_code == 200 and execution_id not in {item["id"] for item in listed.json()}
    listed_all = manager_client.get("/api/v1/agents/executions")
    assert listed_all.status_code == 200 and execution_id not in {item["id"] for item in listed_all.json()}
    assert manager_client.get(f"/api/v1/agents/workflow/{workflow_id}").status_code == 404
    assert manager_client.post("/api/v1/agents/workflow/async", json={"restaurant_id": restaurant["id"]}).status_code == 403
