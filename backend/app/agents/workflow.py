from app.agents.definitions import AGENT_DEFINITIONS, SPECIALIST_ORDER
from copy import deepcopy

from app.agents.providers import GeminiProvider, GeminiProviderError, ProviderError, get_provider
import httpx


class CampaignRunError(Exception):
    def __init__(self, agent, message, progress, outputs, provider, mode, category=None, diagnostic=None):
        super().__init__(message)
        self.agent = agent
        self.progress = progress
        self.outputs = outputs
        self.provider = provider
        self.mode = mode
        self.category = category
        self.diagnostic = diagnostic


def _provider_failure(exc, stage):
    diagnostic = None
    if isinstance(exc, ProviderError):
        if isinstance(exc, GeminiProviderError):
            diagnostic = exc.diagnostic_metadata()
        return exc.public_message, exc.category, diagnostic
    if isinstance(exc, httpx.TimeoutException):
        return f"{stage} timed out. Retry the campaign.", "timeout", diagnostic
    if isinstance(exc, httpx.RequestError):
        return f"{stage} could not be reached. Retry the campaign.", "temporary", diagnostic
    if isinstance(exc, httpx.HTTPStatusError):
        code = exc.response.status_code
        if code == 401:
            return "The AI provider rejected authentication. Check the configured API key.", "authentication", diagnostic
        if code == 403:
            return "The AI provider rejected access. Check API key permissions and project access.", "authentication", diagnostic
        if code == 429:
            return "The AI provider rate limit was reached. Retry the campaign shortly.", "rate_limit", diagnostic
        if code == 404:
            return "The configured AI model is unavailable. Check the selected provider and model setting.", "invalid_model", diagnostic
        if code >= 500:
            return "The AI provider is temporarily unavailable. Retry the campaign shortly.", "temporary", diagnostic
        return "The AI provider rejected the campaign request. Check the model and request configuration.", "request", diagnostic
    if isinstance(exc, (ValueError, RuntimeError)):
        return str(exc), "request", diagnostic
    return "The AI provider could not complete this request. Check backend provider settings and retry.", "provider", diagnostic


def _validate_output(agent, output):
    schema = AGENT_DEFINITIONS[agent].output_schema
    if not isinstance(output, dict):
        raise ValueError("Expected a structured object.")
    missing = [key for key in schema if key not in output]
    if missing:
        raise ValueError(f"Missing required fields: {', '.join(missing)}.")
    for key, expected in schema.items():
        value = output[key]
        if expected == "string" and not isinstance(value, str):
            raise ValueError(f"Field '{key}' must be text.")
        if expected == "array" and not isinstance(value, list):
            raise ValueError(f"Field '{key}' must be a list.")
        if expected == "object" and not isinstance(value, dict):
            raise ValueError(f"Field '{key}' must be an object.")
        if expected == "boolean" and not isinstance(value, bool):
            raise ValueError(f"Field '{key}' must be true or false.")
        if expected == "number" and (isinstance(value, bool) or not isinstance(value, (int, float))):
            raise ValueError(f"Field '{key}' must be a number.")

def _checkpoint(on_checkpoint, outputs, progress):
    if on_checkpoint:
        on_checkpoint(deepcopy(outputs), deepcopy(progress))


def run_campaign(restaurant: dict, campaign: dict, provider=None, *, resume_outputs=None,
                 prior_progress=None, on_checkpoint=None, retry_failed_agent=False):
    provider = provider or get_provider()
    context = {"restaurant": restaurant, "campaign": campaign}
    outputs = deepcopy(resume_outputs or {})
    progress = deepcopy(prior_progress or [])
    for step in progress:
        if step.get("status") in {"running", "retrying"}:
            step["status"] = "interrupted"
            step["detail"] = "Previous attempt was interrupted; resuming from saved work."
    if not progress:
        progress.append({"agent": "Project Manager", "status": "completed", "detail": "Campaign scope set; specialist workstreams and Quality Assurance assigned."})

    failed_step = next((step for step in reversed(progress) if step.get("status") == "failed"), None)
    if retry_failed_agent:
        if not failed_step:
            raise ValueError("There is no failed workflow agent to retry.")
        progress.append({"agent": failed_step.get("agent", "Campaign"), "status": "retry_requested", "detail": "Retrying the failed agent, then continuing remaining workflow steps."})

    previous_retry_observer = None

    def retry_observer(agent, retry_number, delay, status_code, google_status):
        reason = "temporary network error" if status_code is None else f"HTTP {status_code}" + (f" ({google_status})" if google_status else "")
        progress.append({
            "agent": agent,
            "status": "retrying",
            "detail": f"Gemini returned a {reason}. Retry {retry_number} of 3 in {delay} seconds.",
        })
        _checkpoint(on_checkpoint, outputs, progress)

    if isinstance(provider, GeminiProvider):
        previous_retry_observer = provider.retry_observer
        provider.retry_observer = retry_observer

    def saved_output(name):
        if name not in outputs:
            return None
        try:
            _validate_output(name, outputs[name])
        except (ValueError, TypeError):
            outputs.pop(name, None)
            return None
        return outputs[name]

    def run_agent(name, phase):
        definition = AGENT_DEFINITIONS[name]
        progress.append({"agent": name, "status": "running", "detail": f"Running {phase}."})
        active_index = len(progress) - 1
        _checkpoint(on_checkpoint, outputs, progress)
        try:
            output = provider.generate(name, definition.system_instructions, {
                **context,
                "agent_outputs": outputs,
                "agent": {"name": name, "responsibility": definition.responsibility, "output_schema": definition.output_schema},
            })
            _validate_output(name, output)
        except Exception as exc:
            detail, category, diagnostic = _provider_failure(exc, "The AI provider")
            retried = any(step.get("agent") == name and step.get("status") == "retrying" for step in progress[active_index + 1:])
            if retried:
                progress[active_index].update({"status": "retried", "detail": "Temporary errors occurred during this attempt."})
                progress.append({"agent": name, "status": "failed", "error": detail})
            else:
                progress[active_index].update({"status": "failed", "error": detail})
            failed_index = len(progress) - 1
            if diagnostic:
                progress[failed_index]["diagnostic"] = diagnostic
            if name == "Project Manager" and progress and progress[0].get("agent") == "Project Manager":
                progress[0].update({"status": "failed", "detail": "Final campaign summary could not be completed."})
            _checkpoint(on_checkpoint, outputs, progress)
            raise CampaignRunError(name, detail, progress, outputs, provider.name, provider.mode, category, diagnostic) from None
        outputs[name] = output
        retried = any(step.get("agent") == name and step.get("status") == "retrying" for step in progress[active_index + 1:])
        if retried:
            progress[active_index].update({"status": "retried", "detail": "Temporary errors occurred during this attempt."})
            progress.append({"agent": name, "status": "completed", "detail": "Deliverable saved after automatic retries."})
        else:
            progress[active_index] = {"agent": name, "status": "completed", "detail": "Deliverable saved."}
        _checkpoint(on_checkpoint, outputs, progress)
        return output

    try:
        for name in SPECIALIST_ORDER:
            if saved_output(name) is not None:
                if not any(step.get("agent") == name and step.get("status") == "completed" for step in progress):
                    progress.append({"agent": name, "status": "completed", "detail": "Saved deliverable reused during resume."})
                    _checkpoint(on_checkpoint, outputs, progress)
                continue
            run_agent(name, "specialist work")

        # QA cannot run until every required specialist output is saved and valid.
        if not all(saved_output(name) is not None for name in SPECIALIST_ORDER):
            raise CampaignRunError("Quality Assurance", "Quality Assurance waits until all specialist deliverables are complete.", progress, outputs, provider.name, provider.mode, "request")

        qa = saved_output("Quality Assurance")
        if qa is None:
            qa = run_agent("Quality Assurance", "quality review")

        if saved_output("Project Manager") is None:
            run_agent("Project Manager", "final campaign summary")
        if progress and progress[0].get("agent") == "Project Manager":
            progress[0].update({"status": "completed", "detail": "Campaign coordination and final summary completed."})
            _checkpoint(on_checkpoint, outputs, progress)
    finally:
        if isinstance(provider, GeminiProvider):
            provider.retry_observer = previous_retry_observer

    return {"outputs": outputs, "qa_feedback": qa, "progress": progress, "provider": provider.name, "mode": provider.mode, "status": "completed" if qa.get("approved") else "needs_revision"}

