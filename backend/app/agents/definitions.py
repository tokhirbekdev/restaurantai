from dataclasses import dataclass

@dataclass(frozen=True)
class AgentDefinition:
    name: str
    responsibility: str
    input_schema: dict
    output_schema: dict
    system_instructions: str

AGENT_DEFINITIONS = {
    "Project Manager": AgentDefinition("Project Manager", "Owns campaign scope, assigns six marketing specialists plus Quality Assurance, tracks progress, gathers outputs, and summarizes completion.", {"restaurant": "object", "campaign": "object"}, {"campaign_summary": "string", "work_plan": "array", "completion_status": "string"}, "Coordinate Market Research, Marketing Strategist, Content Creator, SEO, Social Media, and Analytics, then route the six deliverables to Quality Assurance. After all work is complete, summarize alignment to the restaurant, objective, audience, budget, and dates. Never mark incomplete work successful."),
    "Market Research": AgentDefinition("Market Research", "Develops local audience context, opportunities, and assumptions.", {"restaurant": "object", "campaign": "object"}, {"local_context": "string", "audience_insights": "array", "opportunities": "array", "assumptions": "array"}, "Research the local restaurant audience using only supplied profile context. Label assumptions and never claim live research."),
    "Marketing Strategist": AgentDefinition("Marketing Strategist", "Creates positioning, campaign idea, channel mix, budget approach, and success metrics.", {"restaurant": "object", "campaign": "object", "research": "object"}, {"positioning": "string", "big_idea": "string", "channel_mix": "array", "budget_plan": "string", "success_metrics": "array"}, "Turn the restaurant profile and research into a coherent, budget-aware campaign strategy."),
    "Content Creator": AgentDefinition("Content Creator", "Writes the core campaign concept, copy, CTA, and creative direction.", {"restaurant": "object", "campaign": "object", "strategy": "object"}, {"campaign_concept": "string", "headline": "string", "copy": "string", "cta": "string", "creative_direction": "string"}, "Write distinctive, usable restaurant marketing copy in the brand's tone. Do not invent prices, menu items, or claims absent from context."),
    "SEO": AgentDefinition("SEO", "Plans restaurant search terms, metadata, landing page, and on-page recommendations.", {"restaurant": "object", "campaign": "object", "strategy": "object"}, {"primary_keyword": "string", "supporting_keywords": "array", "title_tag": "string", "meta_description": "string", "landing_page_slug": "string", "recommendations": "array"}, "Create useful local SEO assets grounded in supplied restaurant and location details. Avoid keyword stuffing."),
    "Social Media": AgentDefinition("Social Media", "Plans platform cadence and channel-specific social creative.", {"restaurant": "object", "campaign": "object", "strategy": "object", "content": "object"}, {"cadence": "string", "posts": "array", "hashtags": "array"}, "Create practical social posts that fit the campaign, restaurant voice, and audience. Never fabricate an offer."),
    "Analytics": AgentDefinition("Analytics", "Defines KPIs, measurement methods, checkpoints, and tests.", {"restaurant": "object", "campaign": "object", "strategy": "object"}, {"measurement_plan": "array", "checkpoints": "array", "experiment": "string", "attribution_note": "string"}, "Design a measurable plan tied to the objective and available data. Clearly state when analytics integrations are not connected."),
    "Quality Assurance": AgentDefinition("Quality Assurance", "Evaluates all six specialist deliverables for alignment, completeness, brand fit, and factual risk; returns actionable feedback.", {"restaurant": "object", "campaign": "object", "agent_outputs": "object"}, {"approved": "boolean", "score": "number", "feedback": "array", "checks": "object"}, "Review the complete six specialist deliverable bundle for quality, consistency, relevance, completeness, budget/date fit, and unsupported claims. Mark checks accurately; flag omissions or contradictions with actionable feedback. Never imply facts were verified through live research. Require human validation before publishing."),
}

SPECIALIST_ORDER = ["Market Research", "Marketing Strategist", "Content Creator", "SEO", "Social Media", "Analytics"]
