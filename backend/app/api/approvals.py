import csv
import io
import json
from email.message import EmailMessage

from fastapi import APIRouter, Depends, HTTPException, Response
from pydantic import BaseModel, Field
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.auth import get_current_user
from app.database import get_db
from app.models.restaurant import Approval, Campaign
from app.models.user import User
from app.api.workforce import accessible_restaurant_ids, restaurant_scope

router = APIRouter(prefix="/approvals", tags=["approvals"])


class ApprovalCreate(BaseModel):
    decision: str = Field(pattern=r"^(approved|rejected)$")
    notes: str = Field(default="", max_length=4000)


def approval_payload(approval: Approval) -> dict:
    return {"id": approval.id, "campaign_id": approval.campaign_id, "decision": approval.decision,
            "reviewer": approval.reviewer, "notes": approval.notes, "created_at": approval.created_at}


def safe_csv_cell(value) -> str:
    text = "" if value is None else str(value)
    if text.lstrip(" \t\r\n").startswith(("=", "+", "-", "@")):
        return "'" + text
    return text


@router.get("")
def list_approvals(db: Session = Depends(get_db), user: User = Depends(get_current_user)):
    restaurant_ids = accessible_restaurant_ids(db, user, "campaigns.approve")
    rows = db.scalars(select(Approval).join(Campaign, Campaign.id == Approval.campaign_id)
                      .where(Campaign.restaurant_id.in_(restaurant_ids)).order_by(Approval.id.desc())).all()
    return [approval_payload(row) for row in rows]


@router.post("/campaigns/{campaign_id}", status_code=201)
def decide_campaign(campaign_id: int, payload: ApprovalCreate, db: Session = Depends(get_db), user: User = Depends(get_current_user)):
    campaign = db.get(Campaign, campaign_id)
    if campaign is None:
        raise HTTPException(status_code=404, detail="Campaign not found")
    restaurant_scope(db, campaign.restaurant_id, user, "campaigns.approve")
    if campaign.status not in {"completed", "needs_revision"}:
        raise HTTPException(status_code=409, detail="Only finished campaigns can be reviewed.")
    if payload.decision == "approved" and (campaign.status != "completed" or (campaign.qa_feedback or {}).get("approved") is not True):
        raise HTTPException(status_code=409, detail="Only completed campaigns that pass quality review can be approved.")
    entry = Approval(campaign_id=campaign.id, owner_user_id=user.id, decision=payload.decision,
                     reviewer=user.email, notes=payload.notes.strip())
    db.add(entry)
    campaign.approval_status = payload.decision
    db.commit()
    db.refresh(entry)
    return approval_payload(entry)


@router.get("/campaigns/{campaign_id}/export.csv")
def export_campaign_csv(campaign_id: int, db: Session = Depends(get_db), user: User = Depends(get_current_user)):
    campaign = db.get(Campaign, campaign_id)
    if campaign is None:
        raise HTTPException(status_code=404, detail="Campaign not found")
    restaurant_scope(db, campaign.restaurant_id, user, "campaigns.view")
    output = io.StringIO(newline="")
    writer = csv.writer(output)
    writer.writerow(["campaign_id", "campaign_name", "status", "provider", "mode", "agent", "output_json"])
    outputs = campaign.agent_outputs if isinstance(campaign.agent_outputs, dict) else {}
    for agent, content in outputs.items():
        writer.writerow([safe_csv_cell(value) for value in (campaign.id, campaign.name, campaign.status, campaign.provider, campaign.mode, agent,
                         json.dumps(content, ensure_ascii=False, separators=(",", ":")))])
    filename = f"campaign-{campaign.id}-export.csv"
    return Response("\ufeff" + output.getvalue(), media_type="text/csv; charset=utf-8",
                    headers={"Content-Disposition": f'attachment; filename="{filename}"', "Cache-Control": "no-store"})


@router.get("/campaigns/{campaign_id}/email-draft.eml")
def export_email_draft(campaign_id: int, db: Session = Depends(get_db), user: User = Depends(get_current_user)):
    campaign = db.get(Campaign, campaign_id)
    if campaign is None:
        raise HTTPException(status_code=404, detail="Campaign not found")
    restaurant_scope(db, campaign.restaurant_id, user, "campaigns.view")
    latest = db.scalar(select(Approval).where(Approval.campaign_id == campaign.id).order_by(Approval.id.desc()).limit(1))
    message = EmailMessage()
    message["Subject"] = f"[DRAFT - NOT SENT] Campaign briefing: {campaign.name}"
    message["X-Agency-Status"] = "DRAFT - NOT SENT"
    message.set_content("Campaign: " + campaign.name + "\nStatus: " + campaign.status + "\nProvider: " + campaign.provider + " (" + campaign.mode + ")\n\nObjective: " + campaign.objective + "\nTarget audience: " + campaign.target_audience + "\n\nApproval status: " + (latest.decision if latest else "pending human review") + "\n\nThis is a draft for human review. It has not been sent.\n")
    filename = f"campaign-{campaign.id}-briefing-draft.eml"
    return Response(message.as_string(), media_type="message/rfc822",
                    headers={"Content-Disposition": f'attachment; filename="{filename}"', "Cache-Control": "no-store"})
