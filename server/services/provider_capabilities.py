"""What our adapters implement. A text reply never certifies other operations."""

from contextvars import ContextVar

from core.llm_client import CLI_BINARIES, OPENAI_COMPAT_ALIASES, STREAMING_CLIS, LLMError

CLI = {"claude_cli": "claude", **{pid: spec[0] for pid, spec in CLI_BINARIES.items()}}
LISTABLE = {*OPENAI_COMPAT_ALIASES, "openai", "openai_compatible"}
TEXT = {*CLI, *LISTABLE, "azure", "azure_foundry", "anthropic", "gemini", "vertex", "bedrock"}
FIXED_MODEL = {"amp_cli", "kimi_cli"}
TASKS = ("plan", "draft", "edit", "revise", "check", "voice", "chat", "research", "extract",
         "suggest", "reflect", "import", "beta_summary", "marketing", "cover_concepts")
# Namespace studio-wide task defaults in the existing unique RoleDefault store.
TASK_PREFIX = "task:"
active_task: ContextVar[str] = ContextVar("active_task", default="")


def describe(pid: str) -> dict:
    text = pid in TEXT
    buffered = pid in (set(CLI_BINARIES) - STREAMING_CLIS) or pid in {"gemini", "vertex"}
    return {
        "text": text,
        "streaming": ("buffered" if buffered else "native") if text else "unsupported",
        "models": "discovery" if pid in LISTABLE else "presets" if pid == "claude_cli" else "unsupported",
        "model_override": text and pid not in FIXED_MODEL,
        "login_check": pid in ("claude_cli", "codex_cli"),
        "temperature": text and pid not in CLI,
        "context_tokens": None,
        "vision": "model-dependent" if pid in ("ollama", "openai") else "unsupported", "ocr": "unsupported", "embeddings": "model-dependent" if pid in ("ollama", "openai") else "unsupported",
    }


def validate(pid: str, model: str) -> None:
    if pid == "fake":
        return
    if pid not in TEXT:
        raise LLMError("This connection does not support text generation.")
    if model and pid in FIXED_MODEL:
        raise LLMError("Model override unsupported. Clear the model to use the CLI default.")
    if pid in CLI and model and (model.startswith("-") or any(not c.isprintable() or c.isspace() or c in '&|<>^%"' for c in model)):
        raise LLMError("Invalid CLI model identifier.")
    name = model.lower()
    if ((pid in {"codex_cli", "openai"} and name.startswith("claude-"))
            or (pid in {"anthropic", "claude_cli"} and name.startswith("gpt-"))):
        raise LLMError("Incompatible model for this provider.")


def diagnostic(exc: Exception) -> tuple[str, str]:
    """Map errors to bounded messages. Exceptions may contain secrets or manuscript excerpts."""
    from .dispatch_policy import Denied
    if isinstance(exc, Denied):
        return "paused", str(exc)
    detail = str(exc).lower()
    if "not found on path" in detail:
        return "missing", "CLI missing. Install it and restart the studio."
    if any(x in detail for x in ("401", "403", "unauthorized", "invalid api key", "authentication",
                                  "not logged in", "sign in required")):
        return "auth_failed", "Sign in again or check the API key."
    if any(x in detail for x in ("context length", "context_length", "context window", "prompt is too long")):
        return "context_limit", "The prompt exceeds the route limit. Shorten the request."
    if any(x in detail for x in ("404", "model not found", "invalid model", "unknown model", "incompatible model",
                                  "invalid cli model", "model override unsupported", "model_not_found")):
        return "model_rejected", "Check the model or deployment name for this connection."
    if isinstance(exc, (TimeoutError, ConnectionError)) or any(x in detail for x in ("connection", "refused", "timed out")):
        return "unreachable", "Couldn't reach the server. Check the endpoint and try again."
    if "429" in detail or "rate limit" in detail:
        return "rate_limited", "Rate limited. Try again later."
    return "failed", "Request failed. Check the connection settings and try again."
