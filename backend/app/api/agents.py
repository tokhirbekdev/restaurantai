import logging
import json
import time
from uuid import uuid4
from fastapi import APIRouter, BackgroundTasks, Depends, HTTPException, status
from pydantic import BaseModel, Field
from sqlalchemy import select, func, or_, and_
from sqlalchemy.orm import Session

from app.auth import get_current_user
from app.database import SessionLocal, get_db
from app.models.restaurant import AgentExecution, Campaign, Restaurant
from app.models.user import User
from app.models.workforce import AgentEmployeeAssignment, EmployeeMembership, WorkforceTask
from app.agents.product_agents import PRODUCT_AGENTS, validate_product_input, validate_product_output
from app.agents.providers import GeminiProviderError, get_provider, provider_configuration
from app.api.social import generate_image_asset
from app.api.workforce import ROLE_PERMISSIONS, accessible_restaurant_ids, restaurant_scope

router = APIRouter(prefix="/agents", tags=["AI agents"])
logger = logging.getLogger(__name__)
ORDER = ["marketing-strategist", "content-creator", "designer", "seo-specialist", "social-media-manager", "campaign-manager", "data-analyst", "quality-assurance"]

class AgentRequest(BaseModel):
    restaurant_id: int
    inputs: dict = Field(default_factory=dict)
    context: dict = Field(default_factory=dict)

def owned_restaurant(db, restaurant_id, user, permission="agents.execute"):
    row, _ = restaurant_scope(db, restaurant_id, user, permission)
    return row

def base_context(restaurant):
    return {"restaurant": {"name": restaurant.name, "description": restaurant.description, "type": restaurant.restaurant_type, "restaurant_type": restaurant.restaurant_type,
            "location": restaurant.location, "address": restaurant.address, "website": restaurant.website,
            "brand_tone": restaurant.brand_tone, "language": restaurant.preferred_language,
            "target_audience": restaurant.target_audience, "marketing_goals": restaurant.marketing_goals}}

def real_metrics(db, user, restaurant):
    return {"campaign_count": db.scalar(select(func.count()).select_from(Campaign).where(Campaign.restaurant_id == restaurant.id)) or 0,
            "campaigns_approved": db.scalar(select(func.count()).select_from(Campaign).where(Campaign.restaurant_id == restaurant.id, Campaign.approval_status == "approved")) or 0,
            "external_reach": None, "external_engagement": None, "external_sales": None,
            "source": "RestaurantAI database; no Meta performance integration is connected."}


def generate_product_output(provider, slug, definition, context, inputs):
    schema = PRODUCT_AGENTS[slug]["schema"]
    expected = {field: {"str": "string", "list": "array", "bool": "boolean", "num": "number"}[kind]
                for field, kind in schema.items()}
    json_schema = {
        "type": "object",
        "properties": {field: {"type": kind} for field, kind in expected.items()},
        "required": list(expected),
    }
    request_context = {**context, "_response_json_schema": json_schema} if provider.name == "gemini" and provider.mode == "live" else context
    instructions = (f"{definition['instructions']} Required keys and value types: {json.dumps(expected)}. "
                    "Return every required key with the specified type.")
    can_retry = provider.name == "gemini" and provider.mode == "live"
    attempts = 2 if can_retry else 1
    for attempt in range(attempts):
        prompt = instructions
        if attempt:
            prompt += " The previous response could not be parsed or did not match the required fields. Correct the response and return only one complete JSON object; do not add Markdown or commentary."
        try:
            generated = provider.generate(definition["name"], prompt, request_context)
        except GeminiProviderError as exc:
            if not can_retry or attempt + 1 == attempts or exc.category != "malformed_response":
                raise
            metadata = exc.diagnostic_metadata()
            logger.warning(
                "Retrying malformed Gemini structured output agent=%s category=%s parse_reason=%s candidate_count=%s",
                slug, exc.category, metadata.get("parse_reason", "unknown"), metadata.get("candidate_count", "unknown"),
            )
            continue
        try:
            return validate_product_output(slug, generated, inputs)
        except ValueError as exc:
            if not can_retry or attempt + 1 == attempts:
                raise
            logger.warning("Retrying Gemini schema-invalid output agent=%s reason=%s", slug, str(exc)[:120])
    raise ValueError("Gemini structured output retry was exhausted.")

def execute_one(slug, db, user, restaurant, inputs, workflow_id="", task_id=None):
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
                         provider=provider.name, mode=provider.mode, input_data=inputs, output_data={}, workflow_id=workflow_id, task_id=task_id)
    db.add(row); db.commit(); db.refresh(row)
    context = {**base_context(restaurant), **inputs, "_product_agent": True}
    try:
        provider_started = time.perf_counter()
        logger.info("Agent provider call started workflow_id=%s agent=%s provider=%s mode=%s", workflow_id, slug, provider.name, provider.mode)
        output = generate_product_output(provider, slug, definition, context, inputs)
        logger.info("Agent provider call finished workflow_id=%s agent=%s elapsed_seconds=%.2f", workflow_id, slug, time.perf_counter() - provider_started)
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
                    image_started = time.perf_counter()
                    logger.info("Agent image generation started workflow_id=%s agent=%s", workflow_id, slug)
                    asset = generate_image_asset(
                        db, user, restaurant, prompt, "professional_food_photography", "1:1"
                    )
                    logger.info("Agent image generation finished workflow_id=%s agent=%s elapsed_seconds=%.2f", workflow_id, slug, time.perf_counter() - image_started)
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
        row.status = "failed"
        if isinstance(exc, GeminiProviderError):
            row.error = exc.public_message[:1000]
            row.output_data = {"diagnostic": exc.diagnostic_metadata()}
            logger.warning("Agent structured output failed workflow_id=%s agent=%s category=%s parse_reason=%s",
                           workflow_id, slug, exc.category, exc.diagnostic_metadata().get("parse_reason", "unknown"))
        else:
            row.error = str(exc)[:1000]
        db.commit(); db.refresh(row)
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
    restaurant, membership = restaurant_scope(db, payload.restaurant_id, user, "agents.execute")
    if membership:
        raise HTTPException(403, "Workforce members must run AI work through an assigned task so configured approvals are enforced")
    result = execute_one(slug, db, user, restaurant, {**payload.inputs, "upstream": payload.context})
    return result

@router.post("/workflow")
def run_workflow(payload: AgentRequest, db: Session = Depends(get_db), user: User = Depends(get_current_user)):
    restaurant, membership = restaurant_scope(db, payload.restaurant_id, user, "agents.execute")
    if membership:
        raise HTTPException(403, "Workforce members must run AI work through assigned tasks so configured approvals are enforced")
    workflow_id = str(uuid4())
    return _execute_workflow(payload, db, user, restaurant, workflow_id)


def _execute_workflow(payload, db, user, restaurant, workflow_id):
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


def execute_workflow_job(workflow_id: str, payload_data: dict, owner_user_id: int, marker_id: int, bind) -> None:
    """Run a coordinated workflow with its own session after returning 202 to the caller."""
    db = SessionLocal(bind=bind)
    try:
        marker = db.get(AgentExecution, marker_id)
        user = db.get(User, owner_user_id)
        restaurant_id = payload_data.get("restaurant_id")
        restaurant = db.get(Restaurant, restaurant_id)
        if marker is None:
            return
        if user is None or restaurant is None:
            marker.status = "failed"
            marker.error = "Workflow could not start because its owner or restaurant is unavailable."
            marker.output_data = {"status": "partial_failure"}
            db.commit()
            return
        try:
            restaurant_scope(db, restaurant.id, user, "agents.execute")
        except HTTPException:
            marker.status = "failed"
            marker.error = "Workflow access was revoked before execution started."
            marker.output_data = {"status": "partial_failure"}
            db.commit()
            return
        try:
            result = _execute_workflow(AgentRequest.model_validate(payload_data), db, user, restaurant, workflow_id)
            marker = db.get(AgentExecution, marker_id)
            marker.status = "completed" if result["status"] == "completed" else "failed"
            marker.error = "" if result["status"] == "completed" else "One or more agents failed."
            marker.output_data = {"status": result["status"]}
            db.commit()
        except Exception as exc:
            db.rollback()
            marker = db.get(AgentExecution, marker_id)
            if marker is not None:
                marker.status = "failed"
                marker.error = "Workflow execution failed unexpectedly. Check backend logs and retry."
                marker.output_data = {"status": "partial_failure"}
                db.commit()
            logger.error("Coordinated agent workflow failed workflow_id=%s exception_type=%s", workflow_id, type(exc).__name__)
    finally:
        db.close()


@router.post("/workflow/async", status_code=status.HTTP_202_ACCEPTED)
def start_workflow(payload: AgentRequest, background_tasks: BackgroundTasks, db: Session = Depends(get_db), user: User = Depends(get_current_user)):
    restaurant, membership = restaurant_scope(db, payload.restaurant_id, user, "agents.execute")
    if membership:
        raise HTTPException(403, "Workforce members must run AI work through assigned tasks so configured approvals are enforced")
    config = provider_configuration()
    workflow_id = str(uuid4())
    marker = AgentExecution(
        owner_user_id=user.id, restaurant_id=restaurant.id, agent_name="Workflow Coordinator", status="running",
        provider=str(config["provider"]), mode=str(config["mode"]), input_data={}, output_data={"status": "running"}, workflow_id=workflow_id,
    )
    db.add(marker)
    db.commit()
    db.refresh(marker)
    background_tasks.add_task(execute_workflow_job, workflow_id, payload.model_dump(), user.id, marker.id, db.get_bind())
    return {"workflow_id": workflow_id, "status": "running"}


@router.get("/workflow/{workflow_id}")
def get_workflow(workflow_id: str, db: Session = Depends(get_db), user: User = Depends(get_current_user)):
    rows = db.scalars(select(AgentExecution).where(AgentExecution.workflow_id == workflow_id).order_by(AgentExecution.id)).all()
    marker = next((row for row in rows if row.agent_name == "Workflow Coordinator"), None)
    if marker is None:
        raise HTTPException(404, "Agent workflow not found")
    _, membership = restaurant_scope(db, marker.restaurant_id, user, "agents.view")
    if membership and membership.branch_id is not None:
        raise HTTPException(404, "Agent workflow not found")
    executions = [serialize(row) for row in rows if row.agent_name != "Workflow Coordinator"]
    done = marker.status != "running"
    all_complete = len(executions) == len(ORDER) and all(row["status"] == "completed" for row in executions)
    result_status = "running" if not done else "completed" if all_complete and marker.status == "completed" else "partial_failure"
    results = {}
    for slug, execution in zip(ORDER, executions):
        results[slug] = execution["output"] if execution["status"] == "completed" else {"error": execution["error"], "status": "failed"}
    return {"workflow_id": workflow_id, "status": result_status, "executions": executions, "results": results}

@router.get("/executions")
def list_executions(restaurant_id: int | None = None, limit: int = 100, db: Session = Depends(get_db), user: User = Depends(get_current_user)):
    limit = min(max(limit, 1), 200)
    if restaurant_id is not None:
        _, membership = restaurant_scope(db, restaurant_id, user, "agents.view")
        query = select(AgentExecution).where(AgentExecution.restaurant_id == restaurant_id)
        if membership:
            visible_tasks = select(WorkforceTask.id).where(WorkforceTask.restaurant_id == restaurant_id)
            if membership.branch_id is not None:
                visible_tasks = visible_tasks.where(or_(WorkforceTask.branch_id == membership.branch_id, WorkforceTask.branch_id.is_(None)))
            if membership.role == "employee":
                assigned_agents = select(AgentEmployeeAssignment.agent_id).where(AgentEmployeeAssignment.employee_id == membership.id)
                visible_tasks = visible_tasks.where(or_(WorkforceTask.employee_id == membership.id, WorkforceTask.agent_id.in_(assigned_agents)))
            # Membership users may only see executions attached to tasks in their
            # authorized branch/assignment scope. Legacy owner executions with a
            # null task_id are not implicitly visible through a restaurant membership.
            query = query.where(AgentExecution.task_id.in_(visible_tasks))
    else:
        if user.platform_role == "super_admin":
            restaurant_ids = accessible_restaurant_ids(db, user, "agents.view")
            query = select(AgentExecution).where(AgentExecution.restaurant_id.in_(restaurant_ids))
        else:
            owned_ids = select(Restaurant.id).where(Restaurant.owner_user_id == user.id)
            visibility = [AgentExecution.restaurant_id.in_(owned_ids)]
            memberships = db.scalars(select(EmployeeMembership).where(
                EmployeeMembership.user_id == user.id, EmployeeMembership.status == "active",
            )).all()
            for membership in memberships:
                grants = set(membership.permissions) if membership.permissions is not None else set(ROLE_PERMISSIONS.get(membership.role, set()))
                if "agents.view" not in grants:
                    continue
                visible_tasks = select(WorkforceTask.id).where(WorkforceTask.restaurant_id == membership.restaurant_id)
                if membership.branch_id is not None:
                    visible_tasks = visible_tasks.where(or_(
                        WorkforceTask.branch_id == membership.branch_id, WorkforceTask.branch_id.is_(None),
                    ))
                if membership.role == "employee":
                    assigned_agents = select(AgentEmployeeAssignment.agent_id).where(
                        AgentEmployeeAssignment.employee_id == membership.id,
                    )
                    visible_tasks = visible_tasks.where(or_(
                        WorkforceTask.employee_id == membership.id,
                        WorkforceTask.agent_id.in_(assigned_agents),
                    ))
                visibility.append(and_(AgentExecution.restaurant_id == membership.restaurant_id,
                                       AgentExecution.task_id.in_(visible_tasks)))
            query = select(AgentExecution).where(or_(*visibility))
    return [serialize(row) for row in db.scalars(query.order_by(AgentExecution.created_at.desc()).limit(limit)).all()]

@router.get("/executions/{execution_id}")
def get_execution(execution_id: int, db: Session = Depends(get_db), user: User = Depends(get_current_user)):
    row = db.get(AgentExecution, execution_id)
    if row is None: raise HTTPException(404, "Agent execution not found")
    _, membership = restaurant_scope(db, row.restaurant_id, user, "agents.view")
    if membership:
        if row.task_id is None:
            raise HTTPException(404, "Agent execution not found")
        task = db.get(WorkforceTask, row.task_id)
        if task is None or task.restaurant_id != row.restaurant_id:
            raise HTTPException(404, "Agent execution not found")
        if membership.branch_id is not None and task.branch_id not in {None, membership.branch_id}:
            raise HTTPException(404, "Agent execution not found")
        if membership.role == "employee":
            is_assigned_agent = task.agent_id is not None and db.scalar(select(AgentEmployeeAssignment.id).where(
                AgentEmployeeAssignment.agent_id == task.agent_id,
                AgentEmployeeAssignment.employee_id == membership.id,
            )) is not None
            if task.employee_id != membership.id and not is_assigned_agent:
                raise HTTPException(404, "Agent execution not found")
    return serialize(row)
