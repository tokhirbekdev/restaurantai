from uuid import uuid4
from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel, Field
from sqlalchemy import select, func
from sqlalchemy.orm import Session

from app.auth import get_current_user
from app.database import get_db
from app.models.restaurant import AgentExecution, Campaign, Restaurant
from app.models.user import User
from app.agents.product_agents import PRODUCT_AGENTS, validate_product_input, validate_product_output
from app.agents.providers import get_provider
from app.api.social import generate_image_asset

router = APIRouter(prefix="/agents", tags=["AI agents"])
ORDER = ["marketing-strategist", "content-creator", "designer", "seo-specialist", "social-media-manager", "campaign-manager", "data-analyst", "quality-assurance"]

class AgentRequest(BaseModel):
    restaurant_id: int
    inputs: dict = Field(default_factory=dict)
    context: dict = Field(default_factory=dict)

def owned_restaurant(db, restaurant_id, user):
    row = db.scalar(select(Restaurant).where(Restaurant.id == restaurant_id, Restaurant.owner_user_id == user.id))
    if row is None:
        raise HTTPException(404, "Restaurant not found")
    return row

def base_context(restaurant):
    return {"restaurant": {"name": restaurant.name, "description": restaurant.description, "type": restaurant.restaurant_type, "restaurant_type": restaurant.restaurant_type,
            "location": restaurant.location, "address": restaurant.address, "website": restaurant.website,
            "brand_tone": restaurant.brand_tone, "language": restaurant.preferred_language,
            "target_audience": restaurant.target_audience, "marketing_goals": restaurant.marketing_goals}}

def real_metrics(db, user, restaurant):
    return {"campaign_count": db.scalar(select(func.count()).select_from(Campaign).where(Campaign.owner_user_id == user.id, Campaign.restaurant_id == restaurant.id)) or 0,
            "campaigns_approved": db.scalar(select(func.count()).select_from(Campaign).where(Campaign.owner_user_id == user.id, Campaign.restaurant_id == restaurant.id, Campaign.approval_status == "approved")) or 0,
            "external_reach": None, "external_engagement": None, "external_sales": None,
            "source": "RestaurantAI database; no Meta performance integration is connected."}

def execute_one(slug, db, user, restaurant, inputs, workflow_id=""):
    definition = PRODUCT_AGENTS[slug]
    if slug == "data-analyst" and "available_metrics" not in inputs:
        inputs = {**inputs, "available_metrics": real_metrics(db, user, restaurant)}
    try: validate_product_input(slug, inputs)
    except ValueError as exc: raise HTTPException(422, str(exc)) from exc
    try:
        provider = get_provider()
    except Exception as exc:
        raise HTTPException(503, "AI provider is unavailable. Check backend provider configuration.") from exc
    row = AgentExecution(owner_user_id=user.id, restaurant_id=restaurant.id, agent_name=definition["name"], status="running",
                         provider=provider.name, mode=provider.mode, input_data=inputs, output_data={}, workflow_id=workflow_id)
    db.add(row); db.commit(); db.refresh(row)
    context = {**base_context(restaurant), **inputs, "_product_agent": True}
    try:
        output = validate_product_output(
            slug,
            provider.generate(definition["name"], definition["instructions"], context),
            inputs,
        )
        if slug == "designer":
            output["image_generated"] = False
            output.pop("image_url", None)
            output.pop("image_id", None)
            if provider.mode == "mock":
                output["provider_status"] = "Simulation mode; no actual image was generated."
            elif provider.name == "gemini" and provider.mode == "live":
                prompts = output.get("image_prompts")
                prompt = next((item.strip() for item in prompts if isinstance(item, str) and item.strip()), "") if isinstance(prompts, list) else ""
                if not prompt:
                    raise ValueError("Designer did not return a usable image prompt. Retry the Designer agent.")
                try:
                    asset = generate_image_asset(
                        db, user, restaurant, prompt, "professional_food_photography", "1:1"
                    )
                except HTTPException as exc:
                    detail = exc.detail
                    failure = detail.get("message", "Gemini image generation failed.") if isinstance(detail, dict) else str(detail)
                    output["provider_status"] = failure
                    output["image_error"] = detail.get("category", "image_generation_failed") if isinstance(detail, dict) else "image_generation_failed"
                    row.output_data = output
                    row.status = "failed"
                    row.error = failure[:1000]
                    db.commit(); db.refresh(row)
                    return serialize(row)
                output.update(asset)
                output["image_generated"] = True
                output["provider_status"] = "Generated with Gemini and saved to your workspace."
            else:
                output["provider_status"] = "Prompt only; actual image generation requires live Gemini and GEMINI_API_KEY."
        row.output_data = output; row.status = "completed"; db.commit(); db.refresh(row)
        return serialize(row)
    except Exception as exc:
        row.status = "failed"; row.error = str(exc)[:1000]; db.commit(); db.refresh(row)
        return serialize(row)

def serialize(row):
    return {"id": row.id, "restaurant_id": row.restaurant_id, "agent": row.agent_name, "status": row.status,
            "provider": row.provider, "mode": row.mode, "inputs": row.input_data, "output": row.output_data,
            "error": row.error, "workflow_id": row.workflow_id, "created_at": row.created_at.isoformat()}

@router.get("")
def list_agents(user: User = Depends(get_current_user)):
    return [{"slug": slug, "name": item["name"], "required_inputs": list(item["inputs"]), "output_fields": list(item["schema"])} for slug, item in PRODUCT_AGENTS.items()]

@router.post("/{slug}/execute")
def execute_agent(slug: str, payload: AgentRequest, db: Session = Depends(get_db), user: User = Depends(get_current_user)):
    if slug not in PRODUCT_AGENTS:
        raise HTTPException(404, "AI agent not found")
    restaurant = owned_restaurant(db, payload.restaurant_id, user)
    result = execute_one(slug, db, user, restaurant, {**payload.inputs, "upstream": payload.context})
    return result

@router.post("/workflow")
def run_workflow(payload: AgentRequest, db: Session = Depends(get_db), user: User = Depends(get_current_user)):
    restaurant = owned_restaurant(db, payload.restaurant_id, user)
    workflow_id = str(uuid4())
    brief = dict(payload.inputs)
    outputs, executions = {}, []
    defaults = {"objective": "Grow awareness", "target_audience": restaurant.target_audience or "Local diners",
                "brief": "Create a restaurant marketing plan", "platform": "instagram", "language": restaurant.preferred_language,
                "start_date": "", "end_date": "", "budget": 0, "location": restaurant.location,
                "website": restaurant.website, "description": restaurant.description, "brand_tone": restaurant.brand_tone}
    brief = {**defaults, **brief}
    for slug in ORDER:
        required = set(PRODUCT_AGENTS[slug]["inputs"])
        agent_inputs = {key: value for key, value in brief.items() if key in required}
        if slug == "data-analyst": agent_inputs["available_metrics"] = real_metrics(db, user, restaurant)
        agent_inputs["upstream"] = outputs
        if slug == "quality-assurance": agent_inputs["content_bundle"] = outputs
        run = execute_one(slug, db, user, restaurant, agent_inputs, workflow_id)
        executions.append(run)
        if run["status"] == "completed": outputs[slug] = run["output"]
        else: outputs[slug] = {"error": run["error"], "status": "failed"}
    return {"workflow_id": workflow_id, "status": "completed" if all(x["status"] == "completed" for x in executions) else "partial_failure",
            "executions": executions, "results": outputs}

@router.get("/executions")
def list_executions(restaurant_id: int | None = None, limit: int = 100, db: Session = Depends(get_db), user: User = Depends(get_current_user)):
    limit = min(max(limit, 1), 200)
    query = select(AgentExecution).where(AgentExecution.owner_user_id == user.id)
    if restaurant_id is not None:
        owned_restaurant(db, restaurant_id, user); query = query.where(AgentExecution.restaurant_id == restaurant_id)
    return [serialize(row) for row in db.scalars(query.order_by(AgentExecution.created_at.desc()).limit(limit)).all()]

@router.get("/executions/{execution_id}")
def get_execution(execution_id: int, db: Session = Depends(get_db), user: User = Depends(get_current_user)):
    row = db.scalar(select(AgentExecution).where(AgentExecution.id == execution_id, AgentExecution.owner_user_id == user.id))
    if row is None: raise HTTPException(404, "Agent execution not found")
    return serialize(row)
