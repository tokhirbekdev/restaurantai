"""Restaurant workspace agents with separate briefs and typed deliverables."""
PRODUCT_AGENTS = {
    "marketing-strategist": {
        "name": "Marketing Strategist", "inputs": ("objective", "target_audience"),
        "schema": {"strategy": "str", "audiences": "list", "channels": "list", "objectives": "list", "plan": "list"},
        "instructions": "Create a restaurant-specific marketing strategy. Segment supplied audiences, choose channels with reasons, and give measurable objectives and ordered actions. Use only supplied facts; label assumptions. Return JSON with strategy, audiences, channels, objectives, plan.",
    },
    "content-creator": {
        "name": "Content Creator", "inputs": ("brief", "platform", "language"),
        "schema": {"caption": "str", "hashtags": "list", "short_description": "str", "language": "str"},
        "instructions": "Write platform-appropriate restaurant social content in the requested language. Do not invent menu items, prices, awards, or promotions. Return JSON with caption, hashtags, short_description, language.",
    },
    "social-media-manager": {
        "name": "Social Media Manager", "inputs": ("objective", "start_date", "end_date", "platform"),
        "schema": {"calendar": "list", "cadence": "str", "draft_status": "str"},
        "instructions": "Create a practical draft content calendar that fits the dates and objective. Posts are drafts and must not claim to be published or scheduled with Meta. Return JSON with calendar (date/platform/topic), cadence, draft_status.",
    },
    "seo-specialist": {
        "name": "SEO Specialist", "inputs": ("location", "website", "description"),
        "schema": {"title": "str", "description": "str", "keywords": "list", "recommendations": "list"},
        "instructions": "Create grounded local restaurant SEO metadata and actionable recommendations based only on supplied business details. Return JSON with title, description, keywords, recommendations.",
    },
    "designer": {
        "name": "Designer", "inputs": ("brief", "platform", "brand_tone"),
        "schema": {"concepts": "list", "image_prompts": "list", "image_generated": "bool", "provider_status": "str"},
        "instructions": "Propose usable visual concepts and precise image-generation prompts for the restaurant. Return JSON with concepts, image_prompts, image_generated, provider_status. The backend generates the image when live Gemini is selected; do not claim an image was generated yourself.",
    },
    "campaign-manager": {
        "name": "Campaign Manager", "inputs": ("objective", "target_audience", "budget", "start_date", "end_date"),
        "schema": {"campaign_name": "str", "objective": "str", "audience": "str", "budget_allocation": "list", "milestones": "list", "status": "str"},
        "instructions": "Organize an executable campaign plan from the supplied brief and upstream strategy/content. Use the exact supplied campaign budget as the total allocation. budget_allocation must be a JSON list of objects, each with a descriptive channel string and numeric amount; amounts must be nonnegative and sum to the campaign budget. Keep milestones within dates and status as draft. Return JSON with campaign_name, objective, audience, budget_allocation, milestones, status.",
    },
    "data-analyst": {
        "name": "Data Analyst", "inputs": ("available_metrics",),
        "schema": {"observations": "list", "trends": "list", "limitations": "list", "recommendations": "list"},
        "instructions": "Analyze only the verified database metrics supplied. If there are no external performance metrics, explicitly say so and do not estimate reach, sales, or engagement. Return JSON with observations, trends, limitations, recommendations.",
    },
    "quality-assurance": {
        "name": "Quality Assurance", "inputs": ("content_bundle",),
        "schema": {"approved": "bool", "score": "num", "issues": "list", "recommendations": "list"},
        "instructions": "Review the supplied content bundle for spelling, restaurant relevance, unsupported claims, price/menu mismatches, and clarity. Mark missing source data as unverifiable. Recommend approval only when no material issue exists. Return JSON with approved, score (0-100), issues, recommendations.",
    },
}

def validate_product_input(slug: str, value: object) -> dict:
    import math

    if not isinstance(value, dict):
        raise ValueError("Agent inputs must be an object")
    definition = PRODUCT_AGENTS[slug]
    missing = [key for key in definition["inputs"] if key not in value]
    if missing:
        raise ValueError(f"Missing required agent inputs: {', '.join(missing)}")
    for key in definition["inputs"]:
        item = value[key]
        if key == "budget":
            if isinstance(item, bool) or not isinstance(item, (int, float)) or not math.isfinite(item) or item < 0 or item > 10_000_000:
                raise ValueError("Agent input 'budget' must be a number between 0 and 10000000")
        elif key in {"available_metrics", "content_bundle"}:
            if not isinstance(item, dict): raise ValueError(f"Agent input '{key}' must be an object")
        elif not isinstance(item, str):
            raise ValueError(f"Agent input '{key}' must be text")
        elif len(item) > 5000:
            raise ValueError(f"Agent input '{key}' is too long")
    return value

def _budget_amount(value: object):
    import math
    from decimal import Decimal, InvalidOperation

    if isinstance(value, bool) or not isinstance(value, (int, float, str)):
        return None
    try:
        amount = Decimal(str(value))
    except (InvalidOperation, ValueError):
        return None
    if not amount.is_finite() or amount < 0 or not math.isfinite(float(amount)):
        return None
    return amount


def _normalize_budget_allocation(value: object, budget: object) -> list[dict]:
    from decimal import Decimal, ROUND_DOWN

    total = _budget_amount(budget)
    if total is None:
        total = Decimal("0")
    total = total.quantize(Decimal("0.01"))

    if isinstance(value, dict):
        if isinstance(value.get("items"), list):
            value = value["items"]
        elif any(key in value for key in ("channel", "name")):
            value = [value]
        else:
            value = [{"channel": channel, "amount": amount} for channel, amount in value.items()]

    entries = []
    if isinstance(value, list):
        for item in value:
            if not isinstance(item, dict):
                continue
            channel = item.get("channel", item.get("name"))
            amount = _budget_amount(item.get("amount", item.get("budget")))
            if not isinstance(channel, str) or not channel.strip() or amount is None:
                continue
            entries.append((channel.strip()[:120], amount))

    if not entries or sum((amount for _, amount in entries), Decimal("0")) <= 0:
        entries = [("Content production", Decimal("40")), ("Local promotion", Decimal("60"))]

    # Preserve model-proposed channel weights while enforcing the exact campaign
    # total. Allocate rounding residue to the final item so the cents add up.
    weight_total = sum((amount for _, amount in entries), Decimal("0"))
    remaining = total
    normalized = []
    for index, (channel, weight) in enumerate(entries):
        if index == len(entries) - 1:
            amount = remaining
        else:
            amount = (total * weight / weight_total).quantize(Decimal("0.01"), rounding=ROUND_DOWN)
            remaining -= amount
        normalized.append({"channel": channel, "amount": float(amount)})
    return normalized


def validate_product_output(slug: str, result: object, inputs: dict | None = None) -> dict:
    if not isinstance(result, dict):
        raise ValueError("Agent response must be a JSON object")
    result = dict(result)
    if slug == "campaign-manager":
        result["budget_allocation"] = _normalize_budget_allocation(
            result.get("budget_allocation"), (inputs or {}).get("budget", 0)
        )
    schema = PRODUCT_AGENTS[slug]["schema"]
    for field, kind in schema.items():
        value = result.get(field)
        valid = {
            "str": lambda x: isinstance(x, str), "list": lambda x: isinstance(x, list),
            "bool": lambda x: isinstance(x, bool), "num": lambda x: isinstance(x, (float, int)) and not isinstance(x, bool),
        }[kind](value)
        if not valid:
            raise ValueError(f"Agent response field '{field}' must be {kind}")
    return result
