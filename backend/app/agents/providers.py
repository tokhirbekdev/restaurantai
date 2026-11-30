import json
import logging
import os
import re
import time
from typing import Any, Callable
from urllib.parse import quote
import httpx

logger = logging.getLogger(__name__)


class ProviderError(Exception):
    """Sanitized provider failure metadata for workflow handling and diagnostics."""

    def __init__(self, *, category: str, public_message: str, status_code: int | None,
                 error_code: str | None, error_type: str | None, diagnostic_message: str,
                 google_code: str | None = None):
        super().__init__(public_message)
        self.category = category
        self.public_message = public_message
        self.status_code = status_code
        self.error_code = error_code
        self.error_type = error_type
        self.diagnostic_message = diagnostic_message
        self.google_code = google_code


class OpenAIProviderError(ProviderError):
    pass


class GeminiProviderError(ProviderError):
    def __init__(self, *, diagnostic_details: dict[str, Any] | None = None, **kwargs):
        super().__init__(**kwargs)
        self.diagnostic_details = diagnostic_details or {}

    def diagnostic_metadata(self) -> dict[str, Any]:
        return {
            "http_status": self.status_code,
            "google_status": self.error_type if self.status_code is not None else None,
            "google_code": self.google_code if self.status_code is not None else None,
            "google_reason": (self.error_code if self.status_code is not None and self.error_code != self.google_code else None),
            "message": self.diagnostic_message[:240],
            **self.diagnostic_details,
        }


def _safe_identifier(value: Any) -> str | None:
    if not isinstance(value, str) or not value:
        return None
    return re.sub(r"[^A-Za-z0-9_.-]", "", value)[:80] or None


def _sanitize_provider_message(value: Any, api_key: str, sensitive_values: list[str] | None = None) -> str:
    if not isinstance(value, str) or not value.strip():
        return "No provider error message was returned."
    message = value.replace(api_key, "[REDACTED]") if api_key else value
    for sensitive_value in sorted(set(sensitive_values or []), key=len, reverse=True):
        if sensitive_value:
            message = message.replace(sensitive_value, "[REQUEST DATA REDACTED]")
    message = re.sub(r"(?i)bearer\s+[^\s,;]+", "Bearer [REDACTED]", message)
    message = re.sub(r"(?i)\bsk-(?:proj-)?[A-Za-z0-9_-]{8,}", "[REDACTED]", message)
    # Cover Gemini's legacy AIza keys and newer AQ.A authorization keys if a
    # provider echoes credentials in its error text.
    message = re.sub(r"\b(?:AIza[0-9A-Za-z_-]{20,}|AQ\.A[A-Za-z0-9_-]{8,})\b", "[REDACTED]", message)
    message = re.sub(r"[\x00-\x1f\x7f]+", " ", message)
    message = re.sub(r"\s+", " ", message).strip()
    return message[:300] or "No provider error message was returned."


def _request_text_values(value: Any) -> list[str]:
    """Collect user supplied text so echoed request values cannot enter diagnostics."""
    if isinstance(value, str):
        return [value]
    if isinstance(value, dict):
        return [text for item in value.values() for text in _request_text_values(item)]
    if isinstance(value, (list, tuple)):
        return [text for item in value for text in _request_text_values(item)]
    return []


def _classify_openai_error(status_code: int | None, code: str | None, error_type: str | None,
                           message: str) -> tuple[str, str]:
    normalized_code = (code or "").lower()
    normalized_type = (error_type or "").lower()
    normalized_message = message.lower()

    if status_code == 401 or normalized_code in {"invalid_api_key", "authentication_error"}:
        return "authentication", "OpenAI authentication failed. Check the configured API key."
    if (normalized_code in {"insufficient_quota", "billing_hard_limit_reached", "billing_not_active"}
            or "insufficient_quota" in normalized_type):
        return "quota", "OpenAI account quota or billing is unavailable. Check billing and usage limits."
    if status_code == 429:
        return "rate_limit", "OpenAI rate limit reached. Retry the campaign shortly."
    if (normalized_code in {"model_not_found", "invalid_model"}
            or (status_code == 404 and "model" in normalized_message and "not found" in normalized_message)):
        return "invalid_model", "The configured OpenAI model is unavailable. Check OPENAI_MODEL and model access."
    if status_code == 403:
        return "authentication", "OpenAI rejected access. Check API key permissions and project access."
    if status_code is None:
        return "temporary", "OpenAI could not be reached. Retry the campaign shortly."
    if status_code >= 500 or status_code in {408, 409}:
        return "temporary", "OpenAI is temporarily unavailable. Retry the campaign shortly."
    return "request", "OpenAI rejected the campaign request. Check the model and request configuration."


def _classify_gemini_error(status_code: int | None, code: str | None, error_type: str | None,
                           message: str) -> tuple[str, str]:
    normalized_code = (code or "").lower()
    normalized_type = (error_type or "").lower()
    normalized_message = message.lower()

    if (normalized_code in {"api_key_invalid", "unauthenticated"} or "api key not valid" in normalized_message):
        return "authentication", "Gemini rejected the API key. Check that GEMINI_API_KEY is valid for the Gemini API."
    if status_code == 401 or normalized_type == "unauthenticated":
        return "authentication", "Gemini returned HTTP 401. Authentication failed; check the configured API key."
    if status_code == 403 or normalized_code == "permission_denied" or normalized_type == "permission_denied":
        return "permission", "Gemini returned HTTP 403. The key lacks access; check API restrictions and Gemini API enablement."
    if (normalized_code in {"quota_exceeded", "billing_not_active", "billing_disabled"}
            or any(term in normalized_message for term in ("quota exceeded", "billing", "no remaining quota"))):
        return "quota", "Gemini quota or billing is unavailable. Check Google AI usage and billing limits."
    if (normalized_code in {"rate_limit_exceeded", "rate_limit"}
            or (status_code == 429 and any(term in normalized_message for term in ("rate limit", "requests per", "tokens per")))):
        return "rate_limit", "Gemini rate limit reached. Retry the campaign shortly."
    model_error = "model" in normalized_message and any(
        phrase in normalized_message for phrase in ("not found", "does not exist", "not supported", "unknown model")
    )
    if (normalized_code in {"model_not_found", "invalid_model", "not_found"} or normalized_type == "not_found"
            or (status_code == 404 and ("model" in normalized_message or not message)) or model_error):
        return "invalid_model", "The configured Gemini model is unavailable. Check GEMINI_MODEL and model access."
    if status_code == 400:
        return "invalid_request", "Gemini returned HTTP 400. The request is invalid; check model support and request format."
    if status_code == 404:
        return "endpoint_not_found", "Gemini returned HTTP 404. Check the model name and generateContent endpoint."
    if status_code == 429:
        # RESOURCE_EXHAUSTED without a quota/billing reason is treated as a rate limit.
        return "rate_limit", "Gemini rate limit reached. Retry the campaign shortly."
    if status_code is None:
        return "temporary", "Gemini could not be reached. Retry the campaign shortly."
    if status_code >= 500 or status_code in {408, 409}:
        return "temporary", "Gemini is temporarily unavailable. Retry the campaign shortly."
    return "request", "Gemini rejected the campaign request. Check the model and request configuration."


def _log_provider_failure(provider: str, status_code: int | None, error_code: str | None, error_type: str | None,
                          message: str) -> None:
    # Log only safe provider error metadata. Never log headers, request bodies, or exception reprs.
    logger.warning(
        "%s request failed status=%s error_code=%s error_type=%s message=%s",
        provider,
        status_code if status_code is not None else "none",
        error_code or "none",
        error_type or "none",
        message,
    )

class MockProvider:
    name = "mock"
    mode = "mock"
    def generate(self, agent: str, system_instructions: str, context: dict[str, Any]) -> dict[str, Any]:
        restaurant = context["restaurant"]
        if context.get("_product_agent") and agent == "Marketing Strategist":
            return {"strategy": f"Build local awareness for {restaurant['name']} with a clear neighborhood story.", "audiences": [context.get("target_audience") or restaurant.get("target_audience") or "Local diners"], "channels": [{"channel": "Instagram", "reason": "Visual discovery"}, {"channel": "Local search", "reason": "High intent"}], "objectives": [context.get("objective", "Grow local awareness")], "plan": ["Confirm current offers and menu details", "Prepare draft creative", "Review results using connected data"]}
        if context.get("_product_agent") and agent == "Content Creator":
            return {"caption": f"Find your next neighborhood favorite at {restaurant['name']}.", "hashtags": ["#LocalEats", "#Restaurant"], "short_description": f"A visit to {restaurant['name']} in {restaurant.get('location') or 'your neighborhood'}.", "language": context.get("language", restaurant.get("language", "English"))}
        if context.get("_product_agent") and agent == "Designer":
            return {"concepts": ["Warm, natural-light restaurant scene using only supplied menu photography."], "image_prompts": [f"Editorial food photography for {restaurant['name']}; use supplied brand colors and real menu items only."], "image_generated": False, "provider_status": "Prompt only; image generation is not configured."}
        if context.get("_product_agent") and agent == "SEO Specialist":
            location = restaurant.get("location") or "local area"
            return {"title": f"{restaurant['name']} | Restaurant in {location}", "description": f"Visit {restaurant['name']} in {location}. Check current opening hours and menu.", "keywords": [f"restaurant in {location}", f"{restaurant['name']} menu"], "recommendations": ["Verify opening hours and publish the current menu", "Add descriptive alt text to real restaurant photos"]}
        if context.get("_product_agent") and agent == "Social Media Manager":
            return {"calendar": [{"date": context.get("start_date", ""), "platform": context.get("platform", "instagram"), "topic": "Meet the restaurant"}, {"date": context.get("end_date", ""), "platform": context.get("platform", "instagram"), "topic": "Current menu highlight"}], "cadence": "Two draft posts across the selected campaign dates", "draft_status": "draft_only; not scheduled or published"}
        if context.get("_product_agent") and agent == "Campaign Manager":
            total = float(context.get("budget", 0))
            return {"campaign_name": f"{restaurant['name']} local awareness", "objective": context.get("objective", "Grow awareness"), "audience": context.get("target_audience", "Local diners"), "budget_allocation": [{"channel": "Content production", "amount": round(total * 0.4, 2)}, {"channel": "Local promotion", "amount": round(total * 0.6, 2)}], "milestones": [{"date": context.get("start_date", ""), "task": "Approve campaign draft"}, {"date": context.get("end_date", ""), "task": "Review available results"}], "status": "draft"}
        if context.get("_product_agent") and agent == "Data Analyst":
            metrics = context.get("available_metrics", {})
            return {"observations": [f"{metrics.get('campaign_count', 0)} campaigns are recorded for this restaurant."], "trends": [], "limitations": [metrics.get("source", "Only available workspace data is used."), "Reach, engagement, and sales data are unavailable without external integrations."], "recommendations": ["Connect verified platform analytics before measuring external performance."]}
        if context.get("_product_agent") and agent == "Quality Assurance":
            bundle = context.get("content_bundle", {})
            failures = [name for name, value in bundle.items() if isinstance(value, dict) and value.get("status") == "failed"]
            issues = [f"{name} failed; review the saved error before approval." for name in failures]
            return {"approved": not issues, "score": 90 if not issues else 60, "issues": issues, "recommendations": ["Verify menu items, prices, dates, and offers with the restaurant before publishing."]}
        if agent == "Review Response":
            review = context.get("review", {})
            return {"response": f"Thank you for sharing your {review.get('rating', '')}-star feedback with {restaurant['name']}. We appreciate you taking the time to let us know about your visit."}
        campaign = context["campaign"]
        name, kind = restaurant["name"], restaurant["restaurant_type"]
        location = restaurant["location"] or "the local neighborhood"
        audience = campaign["target_audience"]
        objective = campaign["objective"]
        if agent == "Project Manager":
            return {"campaign_summary": f"Campaign work for {name} is complete for the objective: {objective}.", "work_plan": ["Market Research", "Marketing Strategist", "Content Creator", "SEO", "Social Media", "Analytics", "Quality Assurance"], "completion_status": "All six specialist deliverables and QA review are recorded; validate factual details before publishing."}
        if agent == "Market Research":
            return {"local_context": f"For {name}, a {kind} in {location}, prioritize nearby residents and people already choosing food and drink experiences in the area.", "audience_insights": [f"{audience} are most receptive to specific menu and occasion cues.", "Convenience, clear value, and a distinctive reason to visit reduce decision friction."], "opportunities": [f"Connect the offer to a recognizable {location} routine.", "Use customer questions and review themes to shape campaign proof points."], "assumptions": ["No paid market data or live competitor feeds were consulted."]}
        if agent == "Marketing Strategist":
            return {"positioning": f"Make {name} the memorable local choice for {objective.lower()}.", "big_idea": f"A taste of {name}, made for your next {location} moment.", "channel_mix": [{"channel":"Instagram","share":40,"role":"Discovery and appetite appeal"},{"channel":"Local partnerships","share":35,"role":"Trust and neighborhood reach"},{"channel":"Email or loyalty","share":25,"role":"Repeat visits"}], "budget_plan": f"Reserve 40% of the ${campaign['budget']:,.0f} budget for production and distribution testing; release remaining spend against engagement and visit-intent signals.", "success_metrics": ["Qualified local reach", "Offer saves or clicks", "Attributed visits or redemptions"]}
        if agent == "Content Creator":
            return {"campaign_concept": f"A locally grounded story about what makes {name} worth a visit.", "headline": f"Make room for {name}", "copy": f"A good {location} day deserves something made with care. Visit {name} for {restaurant.get('description') or kind.lower() + ' favorites'}—and bring someone who would love it too.", "cta": "Plan your visit", "creative_direction": f"Show a real signature dish or drink in natural light, with a recognizable {location} detail and warm, human service."}
        if agent == "SEO":
            slug = name.lower().replace(" ", "-")
            return {"primary_keyword": f"{kind.lower()} in {location}", "supporting_keywords": [f"best {kind.lower()} near me", f"{name} menu", f"where to eat in {location}"], "title_tag": f"{name} | {kind} in {location}", "meta_description": f"Discover {name} in {location}. Explore the menu, plan your visit, and find a new local favorite.", "landing_page_slug": f"/restaurants/{slug}/{campaign['name'].lower().replace(' ', '-')}", "recommendations": ["Include hours, location, menu, and booking links in the page.", "Add descriptive alt text to campaign food photography."]}
        if agent == "Social Media":
            return {"cadence": "3 feed posts and 4 story frames per week", "posts": [{"day":"Tuesday","format":"Reel","idea":f"A 15-second behind-the-scenes look at a signature {kind.lower()} item at {name}.","caption":f"A little care goes into every plate. Find us in {location}."},{"day":"Thursday","format":"Carousel","idea":"Show the campaign offer, the dish, and how to visit.","caption":f"Make your next {location} stop a delicious one. {name} is ready when you are."},{"day":"Saturday","format":"Story","idea":"Share a guest-friendly weekend reminder with directions and opening hours.","caption":"Save this for your next visit."}], "hashtags": ["#LocalEats", "#FoodLovers", f"#{name.replace(' ', '')}"]}
        if agent == "Analytics":
            return {"measurement_plan": [{"metric":"Local reach","method":"Platform insights, weekly"},{"metric":"Offer engagement","method":"Link clicks, saves, and replies"},{"metric":"Visit intent","method":"Tagged offer redemptions or booking referrals"}], "checkpoints": ["Baseline before launch", "Mid-campaign budget and creative review", "Final results against objective"], "experiment": "Compare a food-led creative with a neighborhood-story creative using equal initial spend.", "attribution_note": "Mock plan only; no live analytics or restaurant POS data is connected."}
        if agent == "Quality Assurance":
            outputs = context.get("agent_outputs", {})
            issues = []
            if not outputs.get("Content Creator", {}).get("cta"): issues.append("Add a clear call to action to the lead creative.")
            if len(outputs) < 6: issues.append("Confirm that all six specialist deliverables are present before launch.")
            return {"approved": not issues, "score": 94 if not issues else 78, "feedback": issues or ["Deliverables align to the restaurant profile and campaign objective.", "Validate offer details, dates, links, and budget allocation with the restaurant before publishing."], "checks": {"brand_context": True, "objective_alignment": True, "channel_coverage": len(outputs) >= 6, "human_fact_check_required": True}}
        raise ValueError(f"Unknown agent: {agent}")

class OpenAIProvider:
    """Server-side OpenAI provider. Credentials are never included in errors or output."""
    name = "openai"
    mode = "live"
    def __init__(self, api_key: str, model: str | None = None):
        self.api_key = api_key
        self.model = model or os.getenv("OPENAI_MODEL", "gpt-4o-mini")
    def generate(self, agent: str, system_instructions: str, context: dict[str, Any]) -> dict[str, Any]:
        try:
            response = httpx.post(
                "https://api.openai.com/v1/chat/completions",
                headers={"Authorization": f"Bearer {self.api_key}"},
                json={"model": self.model, "response_format": {"type": "json_object"}, "messages": [
                    {"role": "system", "content": system_instructions + " Return only valid JSON matching the requested output schema."},
                    {"role": "user", "content": json.dumps(context, ensure_ascii=False)},
                ]}, timeout=60,
            )
            response.raise_for_status()
        except httpx.HTTPStatusError as exc:
            status_code = exc.response.status_code
            try:
                payload = exc.response.json()
            except (ValueError, json.JSONDecodeError):
                payload = {}
            error = payload.get("error", {}) if isinstance(payload, dict) else {}
            error = error if isinstance(error, dict) else {}
            error_code = _safe_identifier(error.get("code"))
            error_type = _safe_identifier(error.get("type"))
            diagnostic_message = _sanitize_provider_message(error.get("message"), self.api_key)
            category, public_message = _classify_openai_error(
                status_code, error_code, error_type, diagnostic_message
            )
            _log_provider_failure("OpenAI", status_code, error_code, error_type, diagnostic_message)
            raise OpenAIProviderError(
                category=category,
                public_message=public_message,
                status_code=status_code,
                error_code=error_code,
                error_type=error_type,
                diagnostic_message=diagnostic_message,
            ) from None
        except httpx.TimeoutException as exc:
            diagnostic_message = "OpenAI request timed out."
            _log_provider_failure("OpenAI", None, "timeout", type(exc).__name__, diagnostic_message)
            raise OpenAIProviderError(
                category="temporary",
                public_message="OpenAI request timed out. Retry the campaign shortly.",
                status_code=None,
                error_code="timeout",
                error_type=type(exc).__name__,
                diagnostic_message=diagnostic_message,
            ) from None
        except httpx.RequestError as exc:
            diagnostic_message = _sanitize_provider_message(type(exc).__name__, self.api_key)
            _log_provider_failure("OpenAI", None, "transport_error", type(exc).__name__, diagnostic_message)
            raise OpenAIProviderError(
                category="temporary",
                public_message="OpenAI could not be reached. Retry the campaign shortly.",
                status_code=None,
                error_code="transport_error",
                error_type=type(exc).__name__,
                diagnostic_message=diagnostic_message,
            ) from None
        try:
            data = response.json()["choices"][0]["message"]["content"]
            result = json.loads(data)
        except (KeyError, IndexError, TypeError, json.JSONDecodeError) as exc:
            raise ValueError("The AI provider returned an unreadable response. Retry the campaign.") from exc
        if not isinstance(result, dict):
            raise ValueError("The AI provider returned an invalid structured response. Retry the campaign.")
        return result


class GeminiProvider:
    """Google Gemini generateContent provider; API keys use x-goog-api-key."""
    name = "gemini"
    mode = "live"
    retry_delays = (5, 15, 30)
    retryable_statuses = {429, 500, 502, 503}

    def __init__(self, api_key: str, model: str | None = None):
        self.api_key = api_key
        self.model = model or os.getenv("GEMINI_MODEL", "gemini-3.8-flash")
        self.retry_observer: Callable[[str, int, int, int | None, str | None], None] | None = None

    def _notify_retry(self, agent: str, retry_number: int, delay: int,
                      status_code: int | None, google_status: str | None) -> None:
        if self.retry_observer:
            self.retry_observer(agent, retry_number, delay, status_code, google_status)

    def _raise_http_failure(self, response: httpx.Response, context: dict[str, Any]) -> None:
        status_code = response.status_code
        try:
            payload = response.json()
        except ValueError:
            payload = {}
        error = payload.get("error", {}) if isinstance(payload, dict) else {}
        error = error if isinstance(error, dict) else {}
        details = error.get("details", [])
        reason = None
        if isinstance(details, list):
            for item in details:
                if isinstance(item, dict) and isinstance(item.get("reason"), str):
                    reason = item["reason"]
                    break
        error_code = _safe_identifier(reason or str(error.get("code", "")))
        error_type = _safe_identifier(error.get("status"))
        google_code = _safe_identifier(str(error.get("code", "")))
        diagnostic_message = _sanitize_provider_message(
            error.get("message"), self.api_key, _request_text_values(context)
        )
        category, public_message = _classify_gemini_error(
            status_code, error_code, error_type, diagnostic_message
        )
        raise self._failure(
            status_code=status_code,
            error_code=error_code,
            error_type=error_type,
            diagnostic_message=diagnostic_message,
            category=category,
            public_message=public_message,
            google_code=google_code,
        ) from None

    def _failure(self, *, status_code: int | None, error_code: str | None, error_type: str | None,
                 diagnostic_message: str, category: str, public_message: str,
                 google_code: str | None = None, diagnostic_details: dict[str, Any] | None = None) -> GeminiProviderError:
        _log_provider_failure("Gemini", status_code, error_code, error_type, diagnostic_message)
        return GeminiProviderError(
            category=category,
            public_message=public_message,
            status_code=status_code,
            error_code=error_code,
            error_type=error_type,
            diagnostic_message=diagnostic_message,
            google_code=google_code,
            diagnostic_details=diagnostic_details,
        )

    def generate(self, agent: str, system_instructions: str, context: dict[str, Any]) -> dict[str, Any]:
        model_path = quote(self.model, safe="-_.")
        url = f"https://generativelanguage.googleapis.com/v1beta/models/{model_path}:generateContent"
        provider_context = dict(context)
        response_json_schema = provider_context.pop("_response_json_schema", None)
        generation_config = {"responseMimeType": "application/json"}
        if isinstance(response_json_schema, dict):
            generation_config["responseJsonSchema"] = response_json_schema
        request_body = {
            "systemInstruction": {
                "parts": [{"text": system_instructions + " Return only valid JSON matching the requested output schema."}]
            },
            "contents": [{"role": "user", "parts": [{"text": json.dumps(provider_context, ensure_ascii=False)}]}],
            "generationConfig": generation_config,
        }
        retries = 0
        while True:
            try:
                response = httpx.post(
                    url,
                    headers={"x-goog-api-key": self.api_key},
                    json=request_body,
                    timeout=60,
                )
                response.raise_for_status()
                break
            except httpx.HTTPStatusError as exc:
                response = exc.response
                if response.status_code in self.retryable_statuses and retries < len(self.retry_delays):
                    retry_number = retries + 1
                    delay = self.retry_delays[retries]
                    try:
                        error_payload = response.json().get("error", {})
                    except (ValueError, AttributeError):
                        error_payload = {}
                    google_status = _safe_identifier(error_payload.get("status")) if isinstance(error_payload, dict) else None
                    self._notify_retry(agent, retry_number, delay, response.status_code, google_status)
                    time.sleep(delay)
                    retries += 1
                    continue
                self._raise_http_failure(response, context)
            except httpx.TimeoutException as exc:
                if retries < len(self.retry_delays):
                    retry_number = retries + 1
                    delay = self.retry_delays[retries]
                    self._notify_retry(agent, retry_number, delay, None, None)
                    time.sleep(delay)
                    retries += 1
                    continue
                raise self._failure(
                    status_code=None,
                    error_code="timeout",
                    error_type=type(exc).__name__,
                    diagnostic_message="Gemini request timed out after retries.",
                    category="timeout",
                    public_message="Gemini request timed out after automatic retries. Retry the campaign shortly.",
                ) from None
            except httpx.RequestError as exc:
                if retries < len(self.retry_delays):
                    retry_number = retries + 1
                    delay = self.retry_delays[retries]
                    self._notify_retry(agent, retry_number, delay, None, None)
                    time.sleep(delay)
                    retries += 1
                    continue
                raise self._failure(
                    status_code=None,
                    error_code="transport_error",
                    error_type=type(exc).__name__,
                    diagnostic_message="Gemini could not be reached after automatic retries.",
                    category="temporary",
                    public_message="Gemini could not be reached after automatic retries. Retry the campaign shortly.",
                ) from None

        response_data = {}
        try:
            response_data = response.json()
            candidates = response_data.get("candidates", [])
            candidate = candidates[0] if isinstance(candidates, list) and candidates else {}
            parts = candidate.get("content", {}).get("parts", []) if isinstance(candidate, dict) else []
            text = "".join(part["text"] for part in parts if isinstance(part, dict) and isinstance(part.get("text"), str)) if isinstance(parts, list) else ""
            if not text.strip():
                raise ValueError("no_candidate_text")
            result = _parse_json_object(text)
        except (ValueError, KeyError, IndexError, TypeError, AttributeError) as exc:
            candidates = response_data.get("candidates", []) if isinstance(response_data, dict) else []
            candidate = candidates[0] if isinstance(candidates, list) and candidates and isinstance(candidates[0], dict) else {}
            feedback = response_data.get("promptFeedback", {}) if isinstance(response_data, dict) else {}
            details = {
                "failure_stage": "response_parse",
                "parse_reason": _safe_identifier(str(exc)) or "invalid_response",
                "candidate_count": len(candidates) if isinstance(candidates, list) else 0,
                "finish_reason": _safe_identifier(candidate.get("finishReason")),
                "block_reason": _safe_identifier(feedback.get("blockReason")) if isinstance(feedback, dict) else None,
                "response_chars": len(text) if "text" in locals() and isinstance(text, str) else 0,
            }
            raise self._failure(
                status_code=response.status_code,
                error_code="malformed_response",
                error_type="invalid_json_response",
                diagnostic_message="Gemini response did not contain a parseable JSON object.",
                category="malformed_response",
                public_message="Gemini returned a malformed structured response. Retry the campaign.",
                diagnostic_details=details,
            ) from None
        return result


def _parse_json_object(text: str) -> dict[str, Any]:
    """Parse a JSON object, accepting common Gemini markdown fences or brief wrappers."""
    candidate = text.strip()
    fenced = re.fullmatch(r"```(?:json)?\s*(.*?)\s*```", candidate, re.IGNORECASE | re.DOTALL)
    if fenced:
        candidate = fenced.group(1).strip()
    try:
        parsed = json.loads(candidate)
    except json.JSONDecodeError:
        start = candidate.find("{")
        if start < 0:
            raise ValueError("invalid_json") from None
        try:
            parsed, _ = json.JSONDecoder().raw_decode(candidate[start:])
        except json.JSONDecodeError:
            raise ValueError("invalid_json") from None
    if not isinstance(parsed, dict):
        raise ValueError("json_root_not_object")
    return parsed

def get_provider():
    openai_key = os.getenv("OPENAI_API_KEY", "").strip()
    gemini_key = os.getenv("GEMINI_API_KEY", "").strip()
    requested = (os.getenv("AI_PROVIDER") or "").strip().lower()
    if not requested:
        if gemini_key and not openai_key:
            requested = "gemini"
        elif openai_key and not gemini_key:
            requested = "openai"
        else:
            # With no credentials use mock; with both credentials require an explicit choice.
            requested = "mock"
    if requested == "gemini":
        if not gemini_key:
            raise RuntimeError("Gemini provider is selected, but GEMINI_API_KEY is not configured.")
        return GeminiProvider(gemini_key, os.getenv("GEMINI_MODEL") or "gemini-3.8-flash")
    if requested == "openai":
        if not openai_key:
            raise RuntimeError("OpenAI provider is selected, but OPENAI_API_KEY is not configured.")
        return OpenAIProvider(openai_key, os.getenv("OPENAI_MODEL"))
    if requested != "mock":
        raise RuntimeError("AI_PROVIDER must be one of 'mock', 'openai', or 'gemini'.")
    return MockProvider()


def provider_configuration() -> dict[str, str | bool]:
    """Return safe provider diagnostics for the UI; never expose credential values."""
    openai_key = os.getenv("OPENAI_API_KEY", "").strip()
    gemini_key = os.getenv("GEMINI_API_KEY", "").strip()
    requested = (os.getenv("AI_PROVIDER") or "").strip().lower()
    if not requested:
        if gemini_key and not openai_key:
            requested = "gemini"
        elif openai_key and not gemini_key:
            requested = "openai"
        else:
            requested = "mock"

    if requested == "mock":
        return {"provider": "mock", "mode": "mock", "model": "local deterministic responses", "configured": True, "credential_required": False}
    if requested == "openai":
        return {"provider": "openai", "mode": "live", "model": os.getenv("OPENAI_MODEL") or "gpt-4o-mini", "configured": bool(openai_key), "credential_required": True}
    if requested == "gemini":
        return {"provider": "gemini", "mode": "live", "model": os.getenv("GEMINI_MODEL") or "gemini-3.8-flash", "configured": bool(gemini_key), "credential_required": True}
    return {"provider": "unknown", "mode": "invalid", "model": "", "configured": False, "credential_required": False}
