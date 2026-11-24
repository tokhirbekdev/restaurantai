from datetime import date, datetime
from pydantic import BaseModel, ConfigDict, Field, model_validator

class CampaignCreate(BaseModel):
    restaurant_id: int
    name: str = Field(min_length=3, max_length=180)
    objective: str = Field(min_length=8, max_length=1200)
    target_audience: str = Field(min_length=3, max_length=500)
    budget: float = Field(gt=0, le=10000000)
    start_date: str = Field(pattern=r"^\d{4}-\d{2}-\d{2}$")
    end_date: str = Field(pattern=r"^\d{4}-\d{2}-\d{2}$")
    @model_validator(mode="after")
    def dates_ordered(self):
        try:
            start = date.fromisoformat(self.start_date)
            end = date.fromisoformat(self.end_date)
        except ValueError as exc:
            raise ValueError("start_date and end_date must be valid calendar dates") from exc
        if end < start:
            raise ValueError("end_date must be on or after start_date")
        return self

class CampaignRead(BaseModel):
    model_config = ConfigDict(from_attributes=True)
    id: int
    restaurant_id: int
    name: str
    objective: str
    target_audience: str
    budget: float
    start_date: str
    end_date: str
    status: str
    approval_status: str = "pending_human_review"
    provider: str
    mode: str
    workflow_progress: list[dict]
    agent_outputs: dict
    qa_feedback: dict
    run_started_at: datetime | None = None
    run_id: str | None = None
    created_at: datetime
    restaurant_name: str | None = None


