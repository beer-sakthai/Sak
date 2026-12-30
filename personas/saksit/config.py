"""Filesystem paths, environment-variable names, and startup checks.

Every path and env-var name the package uses is defined here once. No other
module should hard-code a path or read an env var that has a home in this file.
"""

from __future__ import annotations

import json
import os
import re
import sqlite3
from pathlib import Path
from typing import Any

# A regex for common API key prefixes (sk-, rk-, pk-, ck-, ghp-, hf-, github_pat-, sdk-), Google keys (AIza),
# Telegram bot tokens (123456789:ABC...), and AWS Access Key IDs (AKIA/ASIA).
# Handles both underscore (sk_) and hyphen (sk-) used by Anthropic, OpenAI, and HF.
# Updated to catch Stripe consumer keys (ck_ prefix) and LaunchDarkly SDK keys (sdk- prefix).
SECRET_PATTERN = r"\b(?:(?:sk|rk|pk|ck|ghp|hf|github_pat)[-_][a-zA-Z0-9\-_]{20,}|sdk-[0-9a-fA-F-]{20,}|AIza[0-9A-Za-z\-_]{34,}|[0-9]{8,12}:[a-zA-Z0-9_-]{35,}|(?:AKIA|ASIA)[A-Z0-9]{16})\b"  # nosec B105
_SECRET_RE = re.compile(SECRET_PATTERN)

# Multiline regex pattern to detect PEM private key blocks.
_PRIVATE_KEY_RE = re.compile(
    r"-----BEGIN [A-Z ]+ PRIVATE KEY-----[a-zA-Z0-9\s+/=\r\n]+-----END [A-Z ]+ PRIVATE KEY-----"
)

# Credentials embedded in a URL: `scheme://user:password@host` userinfo, a token used as
# the whole userinfo (`scheme://<20+ token characters>@host`; anything shorter is read as a
# user name such as `git`) and query parameters whose name ends in a secret word
# (`?token=...`, `?client_secret=...`, `?X-Amz-Signature=...`). None has a fixed token
# shape, so SECRET_PATTERN cannot catch them.
_URL_CREDENTIALS_RE = re.compile(r"(?<=://)(?:[^/\s:@]+:[^/\s@]+|[A-Za-z0-9_~%-]{20,})@")
_URL_QUERY_SECRET_RE = re.compile(
    r"([?&](?:[a-z0-9]+[_.-])*(?:api_?key|token|key|secret|password|sig|signature)=)[^&#\s]+",
    re.IGNORECASE,
)

# Repository root and bundled resource directories. The package no longer sits
# directly under the repo root (its canonical copy lives at
# personas/sakthai), so walk up from the package to the nearest
# directory holding pyproject.toml — correct both in this monorepo and in an
# exported standalone agent repo where the package sits at the root again.


def _find_repo_root(start: Path) -> Path:
    for candidate in (start, *start.parents):
        if (candidate / "pyproject.toml").is_file() and (candidate / "personas").is_dir():
            return candidate
    for candidate in (start, *start.parents):
        if (candidate / "pyproject.toml").is_file():
            return candidate
    return start


REPO_ROOT = _find_repo_root(Path(__file__).resolve().parent.parent)
PERSONAS_DIR = REPO_ROOT / "personas"
SKILLS_DIR = PERSONAS_DIR / "sakthai" / "skills"
LIBRARY_DIR = PERSONAS_DIR / "shared" / "skills"
SHARED_SKILLS_DIR = PERSONAS_DIR / "shared" / "skills"
AGENTS_SKILLS_DIR = REPO_ROOT / ".agents" / "skills"

# Curated skill catalog at the persona root (pre-dates the SakThai-/Sak- naming
# convention — its skills keep their original lowercase `sakthai-` names).
# Kept as a distinct discovery root rather than folded into LIBRARY_DIR, which
# other code already treats as a synonym for SHARED_SKILLS_DIR.
CURATED_LIBRARY_DIR = Path(__file__).resolve().parent

# The six Sak Family personas `sakthai chat --persona` can address.
PERSONA_NAMES: tuple[str, ...] = ("sakking", "sakthai", "saksee", "saksit", "sakjules", "saktan")


def persona_soul_path(persona: str) -> Path:
    """Path to a persona's SOUL.md identity file."""
    return PERSONAS_DIR / persona / "SOUL.md"


def persona_skills_dir(persona: str) -> Path:
    """Path to PERSONA's own skill overlay: ``personas/<persona>/skills``."""
    if persona not in PERSONA_NAMES:
        raise ValueError(f"Unknown persona {persona!r}; expected one of {PERSONA_NAMES}")
    return PERSONAS_DIR / persona / "skills"


def persona_mcp_config_path(persona: str) -> Path:
    """Path to PERSONA's own MCP manifest: ``personas/<persona>/config/mcp.json``."""
    if persona not in PERSONA_NAMES:
        raise ValueError(f"Unknown persona {persona!r}; expected one of {PERSONA_NAMES}")
    return PERSONAS_DIR / persona / "config" / "mcp.json"


def shared_mcp_config_path() -> Path:
    """Baseline MCP manifest every persona inherits: ``personas/shared/config/mcp.json``."""
    return PERSONAS_DIR / "shared" / "config" / "mcp.json"


def persona_model_defaults(persona: str) -> tuple[str | None, str | None]:
    """PERSONA's preferred ``(provider, model)`` from its own ``config/config.yaml``.

    Reads only the top-level ``model.provider`` / ``model.default`` keys — the
    two that are consistently present and meaningful across every persona's
    config.yaml today. Missing file, unreadable YAML, or missing keys all
    return ``(None, None)`` rather than raising, so callers can simply fall
    back to their own defaults.
    """
    if persona not in PERSONA_NAMES:
        raise ValueError(f"Unknown persona {persona!r}; expected one of {PERSONA_NAMES}")
    path = PERSONAS_DIR / persona / "config" / "config.yaml"
    if not path.is_file():
        return None, None
    import yaml

    try:
        data = yaml.safe_load(path.read_text(encoding="utf-8")) or {}
    except yaml.YAMLError:
        return None, None
    model = data.get("model") if isinstance(data, dict) else None
    if not isinstance(model, dict):
        return None, None
    provider = model.get("provider")
    default_model = model.get("default")
    return (
        provider if isinstance(provider, str) else None,
        default_model if isinstance(default_model, str) else None,
    )


# Environment variables, grouped by how the readiness check treats them.
REQUIRED_ENV_VARS: dict[str, str] = {
    "ANTHROPIC_API_KEY": "Claude API key for `sakthai run` (or sign in with `claude login`)",
}

OPTIONAL_ENV_VARS: dict[str, str] = {
    "ANTHROPIC_AUTH_TOKEN": "Bearer token alternative to ANTHROPIC_API_KEY",  # nosec B105 — description text
    "CLAUDE_CODE_OAUTH_TOKEN": "Claude Code OAuth token alternative to ANTHROPIC_API_KEY",  # nosec B105 — description text
    "GEMINI_API_KEY": "Gemini API key — alternative provider",
    "GOOGLE_API_KEY": "Google API key — alternative provider",
    "OPENAI_API_KEY": "OpenAI API key — alternative provider",
    "OPENAI_API_BASE": "OpenAI API base URL (or use OPENAI_BASE_URL)",
    "OPENAI_BASE_URL": "OpenAI API base URL",
    "CODEX_HOME": "Override Codex CLI home directory (default: ~/.codex)",
    "OPENCODE_API_KEY": "OpenCode Zen/Go API key — alternative provider",  # nosec B105 — description text
    "SAKTHAI_OPENCODE_API_BASE": "OpenCode Zen/Go OpenAI-compatible base URL (default: https://opencode.ai/zen/go/v1)",
    "SAKTHAI_OPENCODE_SESSION": "Pin one OpenCode x-opencode-session ID for every conversation in the process (overrides per-chat IDs)",
    "SAKTHAI_FAST": "Enable fast-track mode for Telegram/systemd launches",
    "SAKTHAI_MODEL": "Default model for Telegram/systemd launches",
    "SAKTHAI_NO_MCP": "Skip external MCP servers for Telegram/systemd launches",
    "SAKTHAI_PROVIDER": "Default provider for Telegram/systemd launches",
    "SAKTHAI_SYSTEM_PROMPT": "Inline system prompt prefix for a persona",
    "SAKTHAI_SYSTEM_PROMPT_FILE": "Path to a persona file prepended to the system prompt",
    "SAKTHAI_WITH_SKILLS": "Comma-separated skill names injected into the system prompt",
    "OLLAMA_HOST": "Ollama host URL (default: http://127.0.0.1:11434)",
    "SAKTHAI_GATEWAY_URL": "Base URL of an OpenAI-compatible AI gateway (OpenRouter, LiteLLM, Vercel, Cloudflare)",
    "SAKTHAI_GATEWAY_API_KEY": "API key/token for the AI gateway (default: nokey)",  # nosec B105 — description text
    "HF_TOKEN": "Hugging Face access token — used by `sakthai hf` and the `huggingface` provider",  # nosec B105
    "SAKTHAI_HF_API_BASE": "Hugging Face Inference Providers router base URL (default: https://router.huggingface.co/v1)",
    "SAKTHAI_HOME": "Override the data directory (default: ~/.sakthai)",
    "SAKTHAI_READ_ALLOW": "Extra paths the read_file tool may read (os.pathsep-separated)",
    "SAKTHAI_WRITE_ALLOW": "Extra paths the file-writing tools may write (os.pathsep-separated); also lets unattended runs use them",
    "SAKTHAI_UNATTENDED_ALLOW": "Let unattended runs call every tool that needs confirmation: 1, true, yes or on (unset = no); run_command also needs SAKTHAI_SHELL_ALLOW",
    "SAKTHAI_MAIL_ALLOW": "Recipients send_outlook_mail may email: addresses or @domain, comma/space separated (unset = none)",
    "SAKTHAI_EGRESS_ALLOW": "Hosts read_url_content and web_fetch_resilient may fetch, comma/space separated; * = any (unset = none)",
    "SAKTHAI_MCP_CONFIG": "Path to a per-persona mcp.json whose servers override the defaults",
    "SAKTHAI_PERSONA": "Which Sak Family persona a Telegram/systemd launch is running as",
    "SAKTHAI_MCP_TIMEOUT": "Seconds to wait for an external MCP server reply (default: 30)",
    "SAKTHAI_EXPERIMENTAL": "Offer draft-track MCP extensions (currently MCP Apps / ui:// resources)",
    "SAKTHAI_MCP_REGISTRY_URL": "Base URL of the MCP registry to sync from (default: the official registry)",
    "SAKTHAI_MCP_SECURITY_LEVEL": "How strictly external MCP servers are validated: strict, balanced (default) or permissive",
    "SAKTHAI_APPROVED_MCP": "External MCP server names allowed under the strict security level, comma/space separated",
    "TELEGRAM_ADMIN_USER_IDS": "Telegram user IDs that may switch persona (unset = only the sole allowed user)",
    "TELEGRAM_ALLOWED_MODELS": "Comma-separated models /model may select (unset = the bot's recommended models)",
    "TELEGRAM_ALLOWED_USER_IDS": "Comma- or space-separated Telegram user IDs allowed to use the bot",
    "TELEGRAM_BOT_TOKEN": "Telegram bot token used by the Telegram gateway",
    "SAKKING_HOME": "Override the SakKing data directory (default: ~/.sakking) for skill sync",
    "SAKTHAI_EVAL_LOG": "Override the local model eval/MLOps log path (default: SAKTHAI_HOME/eval.jsonl)",
    "SAKTHAI_OPENENV_ROOT": "Override the openenv-rl-training repository root path (default: ../openenv-rl-training)",
    "LAUNCHDARKLY_SDK_KEY": "LaunchDarkly SDK key for AgentControl writing assistant",  # nosec B105
    "LD_SDK_KEY": "LaunchDarkly SDK key alias",  # nosec B105
    "LAUNCHDARKLY_AI_CONFIG_KEY": "LaunchDarkly AI config key (default: gensandees-writing-assistant)",
    "LAUNCHDARKLY_PROJECT_KEY": "LaunchDarkly project key (default: default)",
    "LAUNCHDARKLY_ENVIRONMENT_KEY": "LaunchDarkly environment key (default: production)",
    "LD_SERVICE_NAME": "Service name for OpenTelemetry tracking (default: sakthai-writing-assistant)",
    "LD_ENVIRONMENT": "Deployment environment for LaunchDarkly traces (default: production)",
}

# Seconds to wait for an external MCP server's reply, before SAKTHAI_MCP_TIMEOUT.
DEFAULT_MCP_TIMEOUT = 30.0


def resolve_openenv_root() -> Path:
    """Resolve the openenv-rl-training repository root path.

    Priority order:
      1. ``SAKTHAI_OPENENV_ROOT`` environment variable (if set and non-empty).
      2. Sibling checkout: ``<REPO_ROOT>/../openenv-rl-training`` (if present).
      3. Nested checkout: ``<REPO_ROOT>/training/openenv-rl-training`` or ``<REPO_ROOT>/openenv-rl-training`` (if present).
      4. Default fallback to ``<REPO_ROOT>/../openenv-rl-training``.
    """
    override = os.environ.get("SAKTHAI_OPENENV_ROOT", "").strip()
    if override:
        return Path(override).expanduser().resolve()
    candidates = (
        REPO_ROOT.parent / "openenv-rl-training",
        REPO_ROOT / "training" / "openenv-rl-training",
        REPO_ROOT / "openenv-rl-training",
    )
    for cand in candidates:
        if cand.is_dir():
            return cand.resolve()
    return (REPO_ROOT.parent / "openenv-rl-training").resolve()


def sakthai_home() -> Path:
    """Return the data directory, honouring the SAKTHAI_HOME override."""
    override = os.environ.get("SAKTHAI_HOME")
    return Path(override) if override else Path.home() / ".sakthai"


def gemini_extensions_dir() -> Path:
    """Return the Gemini CLI extensions directory, honouring SAKTHAI_HOME/GEMINI_HOME."""
    override = os.environ.get("GEMINI_HOME")
    if override:
        return Path(override) / "extensions"
    sakthai_override = os.environ.get("SAKTHAI_HOME")
    if sakthai_override:
        return Path(sakthai_override).parent / "gemini" / "extensions"
    return Path("~/.gemini/extensions").expanduser()


def sakking_home() -> Path:
    """Return the SakKing data directory, honouring the SAKKING_HOME override."""
    override = os.environ.get("SAKKING_HOME")
    return Path(override) if override else Path.home() / ".sakking"


#: Base URL of the official MCP Registry — the upstream catalog of publicly
#: published MCP servers, maintained by the registry working group.
DEFAULT_MCP_REGISTRY_URL = "https://registry.modelcontextprotocol.io"


def mcp_registry_url() -> str:
    """Base URL of the MCP registry to sync from.

    ``SAKTHAI_MCP_REGISTRY_URL`` points this at a private subregistry — an
    aggregator that implements the same OpenAPI surface — so an organization
    can curate what its agents may discover. Trailing slashes are stripped so
    callers can join paths without doubling them.
    """
    return (os.environ.get("SAKTHAI_MCP_REGISTRY_URL") or DEFAULT_MCP_REGISTRY_URL).rstrip("/")


def registry_cache_path() -> Path:
    """Local cache of the registry listing, one JSON object per line."""
    return sakthai_home() / "registry" / "servers.jsonl"


def sakthai_experimental() -> bool:
    """Whether draft-track MCP extensions are offered.

    Off by default. Gates anything whose upstream specification is still Draft,
    currently the MCP Apps extension (``io.modelcontextprotocol/ui``,
    SEP-1865) — its ``ui://`` resources and the ``_meta.ui`` link on a tool.
    Advertising a draft extension unconditionally would have this server
    promise a shape that is still changing; a host reading it would be entitled
    to hold us to it.

    Truthy set matches the rest of the package: ``{1, true, yes, on}`` after
    ``.strip().lower()``.
    """
    return os.environ.get("SAKTHAI_EXPERIMENTAL", "").strip().lower() in ("1", "true", "yes", "on")


def mcp_security_level() -> str:
    """The security level ``mcp/manager.py`` validates external servers at.

    One of ``strict``, ``balanced`` (the default) or ``permissive``, from
    ``SAKTHAI_MCP_SECURITY_LEVEL``. An unrecognized value falls back to
    ``balanced`` rather than failing a launch over a typo — but note that
    ``strict`` is the fail-closed setting, so a typo gives you *less*
    enforcement, not more. ``sakthai doctor`` reports the level in effect.

    This exists because ``strict`` previously had no way to be requested:
    ``MCPServerValidator.APPROVED_SERVERS`` was an empty dict consulted only in
    strict mode, and the manager hardcoded ``balanced``, so the server
    allow-list was unreachable code that would have denied everything if it had
    ever been reached.
    """
    raw = os.environ.get("SAKTHAI_MCP_SECURITY_LEVEL", "").strip().lower()
    return raw if raw in ("strict", "balanced", "permissive") else "balanced"


def approved_mcp_servers() -> frozenset[str]:
    """External MCP server names allowed under ``strict`` security level.

    ``SAKTHAI_APPROVED_MCP`` takes comma- or space-separated server names,
    matching the ``mcpServers`` keys in the manifest. Unset means the only
    approved servers are those compiled into
    ``MCPServerValidator.APPROVED_SERVERS`` — which is empty, so under
    ``strict`` an unset value denies every external server. That is the
    intended fail-closed direction.
    """
    raw = os.environ.get("SAKTHAI_APPROVED_MCP", "")
    return frozenset(item.strip() for item in raw.replace(",", " ").split() if item.strip())


def mcp_config_override() -> Path | None:
    """Per-persona MCP manifest path from SAKTHAI_MCP_CONFIG, if set.

    Lets each persona (or a single ``sakthai run``) load an extra ``mcp.json``
    whose servers take precedence over the shared defaults — e.g.
    ``personas/saksee/config/mcp.json`` for Playwright + Chrome DevTools.
    """
    override = os.environ.get("SAKTHAI_MCP_CONFIG")
    return Path(override) if override else None


def sakking_skills_dir() -> Path:
    """Directory where SakKing stores its (bundled and learned) skills."""
    return sakking_home() / "skills"


def memory_db_path() -> Path:
    """Path to the shared SQLite memory database."""
    return sakthai_home() / "memory.db"


def persona_memory_db_path(persona: str) -> Path:
    """Path to PERSONA's own memory shard, by convention: ``~/.sakthai/<persona>/memory.db``.

    When ``SAKTHAI_HOME`` is set (e.g. in tests) the path resolves under that
    override so tests get proper isolation.  When unset, falls back to
    ``Path.home() / \".sakthai\"``, matching the production convention used by
    ``infra/vm-agents/sakthai-agent-run.sh`` where ``SAKTHAI_HOME`` is set
    to ``$HOME/.sakthai/$AGENT`` per deployed persona.
    """
    if persona not in PERSONA_NAMES:
        raise ValueError(f"Unknown persona {persona!r}; expected one of {PERSONA_NAMES}")
    base = Path(os.environ.get("SAKTHAI_HOME", Path.home() / ".sakthai"))
    return base / persona / "memory.db"


def persona_extensions_dir(persona: str) -> Path:
    """Directory for PERSONA's own extensions, by convention: ``~/.sakthai/<persona>/extensions``."""
    if persona not in PERSONA_NAMES:
        raise ValueError(f"Unknown persona {persona!r}; expected one of {PERSONA_NAMES}")
    base = Path(os.environ.get("SAKTHAI_HOME", Path.home() / ".sakthai"))
    return base / persona / "extensions"


def persona_extensions_registry_path(persona: str) -> Path:
    """Path to PERSONA's own extensions registry: ``~/.sakthai/<persona>/extensions.json``."""
    if persona not in PERSONA_NAMES:
        raise ValueError(f"Unknown persona {persona!r}; expected one of {PERSONA_NAMES}")
    base = Path(os.environ.get("SAKTHAI_HOME", Path.home() / ".sakthai"))
    return base / persona / "extensions.json"


def sessions_dir() -> Path:
    """Directory where agent session logs are written."""
    return sakthai_home() / "sessions"


def workflow_runs_dir() -> Path:
    """Directory where ``agent_workflow`` run histories are stored.

    The framework in ``apps/sak_agent_dashboard/workflow_engine/`` defaults its own store
    here (reading ``SAKTHAI_HOME`` directly, so it needs no sakthai import and does
    not import this package), which is what lets the web API and the dashboard
    find runs at a known location instead of one relative to whatever directory
    the workflow happened to be launched from.
    """
    return sakthai_home() / "workflow_runs"


def clients_dir() -> Path:
    """Directory where ``sakthai client`` stores provisioned client workspaces.

    Honors ``SAKTHAI_CLIENTS_DIR`` first, then falls back under
    :func:`sakthai_home` so the per-persona ``SAKTHAI_HOME`` convention applies
    here as it does to every other path. With neither set this resolves to
    ``~/.sakthai/clients``, unchanged from before it was routed through here.
    """
    override = os.environ.get("SAKTHAI_CLIENTS_DIR")
    if override:
        return Path(override).expanduser().resolve()
    return sakthai_home() / "clients"


def tool_descriptions_path() -> Path:
    """Path to the custom tool descriptions overrides JSON file."""
    return sakthai_home() / "tool_descriptions.json"


def eval_log_path() -> Path:
    """Path to the local model eval/MLOps JSONL log, honouring SAKTHAI_EVAL_LOG."""
    override = os.environ.get("SAKTHAI_EVAL_LOG")
    return Path(override) if override else sakthai_home() / "eval.jsonl"


def ollama_host() -> str:
    """Return the Ollama host URL, defaulting to http://127.0.0.1:11434.

    The IPv4 literal is used rather than ``localhost`` on purpose: on hosts where
    ``localhost`` resolves to IPv6 ``::1`` while Ollama binds IPv4 only, the agent
    loop would otherwise fail with ``[Errno 111] Connection refused`` even though
    the server is up. ``127.0.0.1`` works everywhere ``localhost`` does.
    """
    return os.environ.get("OLLAMA_HOST", "http://127.0.0.1:11434").rstrip("/")


def mcp_timeout() -> float:
    """Seconds to wait for an external MCP server reply (SAKTHAI_MCP_TIMEOUT).

    Falls back to ``DEFAULT_MCP_TIMEOUT`` when the var is unset, unparseable, or
    non-positive — a bad value should not silently disable the read deadline.
    """
    raw = os.environ.get("SAKTHAI_MCP_TIMEOUT")
    if not raw:
        return DEFAULT_MCP_TIMEOUT
    try:
        value = float(raw)
    except ValueError:
        return DEFAULT_MCP_TIMEOUT
    return value if value > 0 else DEFAULT_MCP_TIMEOUT


def openai_api_base() -> str | None:
    """Return the OpenAI API base URL, honoring OPENAI_BASE_URL or OPENAI_API_BASE."""
    return os.environ.get("OPENAI_BASE_URL") or os.environ.get("OPENAI_API_BASE")


def gateway_base_url() -> str | None:
    """Return the AI-gateway base URL, honoring SAKTHAI_GATEWAY_URL."""
    return os.environ.get("SAKTHAI_GATEWAY_URL")


def huggingface_api_base() -> str:
    """Return the Hugging Face Inference Providers router base URL.

    Honors ``SAKTHAI_HF_API_BASE`` for a self-hosted or region-pinned router;
    defaults to the public router (``https://router.huggingface.co/v1``), which
    is OpenAI-compatible and fronts every model with a hosted Inference Provider.
    """
    return os.environ.get("SAKTHAI_HF_API_BASE", "https://router.huggingface.co/v1").rstrip("/")


def opencode_session_override() -> str | None:
    """Return ``SAKTHAI_OPENCODE_SESSION`` (blank means unset).

    A global opt-in: while set, every conversation in the process sends this one
    ``x-opencode-session`` value, including separate Telegram chats.
    """
    return os.environ.get("SAKTHAI_OPENCODE_SESSION", "").strip() or None


def opencode_api_base() -> str:
    """Return the OpenCode Zen/Go OpenAI-compatible API base URL."""
    return os.environ.get("SAKTHAI_OPENCODE_API_BASE", "https://opencode.ai/zen/go/v1").rstrip("/")


def sakthai_default_provider() -> str | None:
    """Return the default provider override for Telegram/systemd launches."""
    value = os.environ.get("SAKTHAI_PROVIDER", "").strip()
    return value or None


def sakthai_default_model() -> str | None:
    """Return the default model override for Telegram/systemd launches."""
    value = os.environ.get("SAKTHAI_MODEL", "").strip()
    return value or None


def sakthai_fast_mode() -> bool:
    """Return whether Telegram/systemd launches should use fast-track mode."""
    return os.environ.get("SAKTHAI_FAST", "").strip().lower() in {"1", "true", "yes", "on"}


def unattended_tools_allowed() -> bool:
    """Return whether unattended runs may call every tool that needs confirmation."""
    value = os.environ.get("SAKTHAI_UNATTENDED_ALLOW", "")
    return value.strip().lower() in {"1", "true", "yes", "on"}


def write_allow_set() -> bool:
    """Return whether SAKTHAI_WRITE_ALLOW opts in; ``0``, ``false``, ``no`` and ``off`` do not."""
    tokens = os.environ.get("SAKTHAI_WRITE_ALLOW", "").split(os.pathsep)
    return any(token.strip().lower() not in {"", "0", "false", "no", "off"} for token in tokens)


def sakthai_skip_mcp() -> bool:
    """Return whether Telegram/systemd launches should skip external MCP servers."""
    return os.environ.get("SAKTHAI_NO_MCP", "").strip().lower() in {"1", "true", "yes", "on"}


def sakthai_system_prompt_prefix() -> str | None:
    """Return an inline or file-backed system prompt prefix for agent launches."""
    inline = os.environ.get("SAKTHAI_SYSTEM_PROMPT", "")
    if inline.strip():
        return inline
    prompt_file = os.environ.get("SAKTHAI_SYSTEM_PROMPT_FILE", "").strip()
    if not prompt_file:
        return None
    try:
        return Path(prompt_file).read_text(encoding="utf-8").strip()
    except Exception:
        return None


def sakthai_with_skills() -> list[str]:
    """Return comma-separated skills injected into Telegram/systemd launches."""
    raw = os.environ.get("SAKTHAI_WITH_SKILLS", "")
    return [item.strip() for item in raw.replace(",", " ").split() if item.strip()]


def sakthai_persona() -> str | None:
    """Return the persona a Telegram/systemd launch is running as, if set.

    Set per-deployment via ``SAKTHAI_PERSONA`` (see
    ``infra/vm-agents/env-templates/*.env.example`` and
    ``infra/vm-agents/sakthai-agent-run.sh``) — lets a single-token,
    single-process gateway (e.g. the Telegram bot) resolve that persona's own
    skill overlay via ``persona_skills_dir()`` instead of always falling back
    to ``SKILLS_DIR``.
    """
    value = os.environ.get("SAKTHAI_PERSONA")
    value = value.strip() if value else None
    return value if value in PERSONA_NAMES else None


def telegram_bot_token() -> str | None:
    """Return the Telegram bot token, or None when not configured."""
    token = os.environ.get("TELEGRAM_BOT_TOKEN")
    return token.strip() if token and token.strip() else None


def mail_allowlist() -> list[str]:
    """Return the recipients ``send_outlook_mail`` may send to, lower-cased.

    ``SAKTHAI_MAIL_ALLOW`` takes comma- or space-separated entries, each a full
    address (``beer@example.com``) or a domain (``@example.com``). Unset or
    blank means no recipient is allowed: the tool takes its recipient from the
    model, so an injected instruction must not be able to pick one.
    """
    raw = os.environ.get("SAKTHAI_MAIL_ALLOW", "")
    return [item.strip().lower() for item in raw.replace(",", " ").split() if item.strip()]


def egress_allowlist() -> list[str]:
    """Return the hosts the URL-fetching tools may reach, lower-cased.

    ``SAKTHAI_EGRESS_ALLOW`` takes comma- or space-separated host names; ``*``
    allows any public host. Unset or blank means no host is allowed.
    """
    raw = os.environ.get("SAKTHAI_EGRESS_ALLOW", "")
    return [item.strip().lower() for item in raw.replace(",", " ").split() if item.strip()]


def egress_host_allowed(host: str) -> bool:
    """True when ``SAKTHAI_EGRESS_ALLOW`` lets the URL-fetching tools reach ``host``."""
    allowed = egress_allowlist()
    return "*" in allowed or (bool(host) and host.lower() in allowed)


def telegram_allowed_user_ids() -> list[int]:
    """Return the Telegram user IDs allowed to use the bot.

    The env var accepts comma, space, or newline separated integers. Invalid
    tokens are ignored rather than crashing startup.
    """
    return _int_ids("TELEGRAM_ALLOWED_USER_IDS")


def telegram_admin_user_ids() -> list[int] | None:
    """Return the Telegram user IDs that may switch persona, or None when unset.

    A value with no valid ID returns an empty list, so a typo locks everyone out
    instead of falling back to the unset behavior.
    """
    if not os.environ.get("TELEGRAM_ADMIN_USER_IDS", "").strip():
        return None
    return _int_ids("TELEGRAM_ADMIN_USER_IDS")


def telegram_allowed_models() -> tuple[str, ...]:
    """Return the models ``/model`` may select; empty means use the bot's own list."""
    raw = os.environ.get("TELEGRAM_ALLOWED_MODELS", "")
    return tuple(name.strip() for name in raw.split(",") if name.strip())


def _int_ids(name: str) -> list[int]:
    """Parse an env var of comma-, space- or newline-separated integers."""
    raw = os.environ.get(name, "")
    values: list[int] = []
    for chunk in raw.replace(",", " ").split():
        try:
            values.append(int(chunk))
        except ValueError:
            continue
    return values


def telegram_session_db_path(chat_id: int | str) -> Path:
    """Return the persistent memory DB path for one Telegram chat session."""
    return sakthai_home() / "telegram" / str(chat_id) / "memory.db"


def _paths_report() -> dict[str, Any]:
    home = sakthai_home()
    db = memory_db_path()
    return {
        "sakthai_home": str(home),
        "sakthai_home_exists": home.is_dir(),
        "memory_db": str(db),
        "memory_db_exists": db.is_file(),
        "skills_dir": str(SKILLS_DIR),
        "skills_dir_exists": SKILLS_DIR.is_dir(),
    }


def _env_report() -> dict[str, dict[str, Any]]:
    report: dict[str, dict[str, Any]] = {}
    for name, desc in {**REQUIRED_ENV_VARS, **OPTIONAL_ENV_VARS}.items():
        report[name] = {
            "set": bool(os.environ.get(name)),
            "required": name in REQUIRED_ENV_VARS,
            "description": desc,
        }
    return report


def _count_rows(db: Path) -> tuple[int | None, int | None, str | None]:
    """Return (facts, observations, error) by querying the DB read-only."""
    try:
        conn = sqlite3.connect(str(db), timeout=3)
        try:
            facts = conn.execute("SELECT COUNT(*) FROM facts").fetchone()[0]
            obs = conn.execute("SELECT COUNT(*) FROM observations").fetchone()[0]
            return int(facts), int(obs), None
        finally:
            conn.close()
    except Exception as exc:  # corrupt / locked / missing tables
        return None, None, str(exc)


def _memory_report() -> dict[str, Any]:
    db = memory_db_path()
    if not db.is_file():
        return {
            "db_exists": False,
            "db_writable": False,
            "fact_count": None,
            "observation_count": None,
            "error": None,
        }
    facts, obs, error = _count_rows(db)
    return {
        "db_exists": True,
        "db_writable": error is None and os.access(db, os.W_OK),
        "fact_count": facts,
        "observation_count": obs,
        "error": error,
    }


def _skills_report() -> dict[str, Any]:
    count = 0
    if SKILLS_DIR.is_dir():
        count = sum(1 for child in SKILLS_DIR.iterdir() if child.is_dir())
    return {"dir_exists": SKILLS_DIR.is_dir(), "skill_count": count}


def _auth_report() -> dict[str, Any]:
    # Imported lazily so config.py has no hard dependency on the anthropic SDK.
    from .auth import (
        anthropic_credential_source,
        codex_credential_source,
        gateway_credential_source,
        gemini_credential_source,
        huggingface_credential_source,
        load_gemini_cli_token,
        openai_credential_source,
        opencode_credential_source,
    )

    anthropic_source = anthropic_credential_source()
    openai_source = openai_credential_source()
    codex_source = codex_credential_source()
    opencode_source = opencode_credential_source()
    gemini_source = gemini_credential_source()
    gateway_source = gateway_credential_source()
    huggingface_source = huggingface_credential_source()
    return {
        "anthropic_source": anthropic_source,
        "anthropic_ok": anthropic_source is not None,
        "gemini_cli_oauth": load_gemini_cli_token() is not None,
        "openai_source": openai_source,
        "openai_ok": openai_source is not None,
        "codex_source": codex_source,
        "codex_ok": codex_source is not None,
        "opencode_source": opencode_source,
        "opencode_ok": opencode_source is not None,
        "gateway_source": gateway_source,
        "gateway_ok": gateway_source is not None,
        "huggingface_source": huggingface_source,
        "huggingface_ok": huggingface_source is not None,
        "gemini_source": gemini_source,
        "gemini_ok": gemini_source is not None,
    }


def _is_ready(report: dict[str, Any]) -> bool:
    # Readiness means the memory store is usable. The DB is created lazily on
    # first use, so "doesn't exist yet" still counts as ready; only an existing
    # but non-writable DB blocks. Credentials and skills are reported separately
    # and don't gate readiness (offline tools need no key; skills are optional).
    mem = report["memory"]
    return not mem["db_exists"] or bool(mem["db_writable"])


def check_env() -> dict[str, Any]:
    """Gather every startup prerequisite into one structured report.

    Top-level keys: ``paths``, ``env``, ``memory``, ``skills``, ``auth``, and
    ``ready`` (True only when the core components are functional).
    """
    report: dict[str, Any] = {
        "paths": _paths_report(),
        "env": _env_report(),
        "memory": _memory_report(),
        "skills": _skills_report(),
        "auth": _auth_report(),
    }
    report["ready"] = _is_ready(report)
    return report


# Extra values to be redacted (e.g. tokens loaded from disk), populated via register_secret.
_EXTRA_SECRETS: set[str] = set()

# Global cache for exact secrets to avoid rebuilding/sorting and env queries on every call
_cached_exact_secrets_list: list[str] = []
_cached_env_values: dict[str, str | None] = {}
_cached_oauth_stat: tuple[Path, int, int] | None = None
_secrets_dirty: bool = True


def register_secret(secret: str) -> None:
    """Register a value to be masked by redact_secrets.

    Used by the auth layer to register tokens loaded from disk so they are
    redacted even if they aren't in the environment.
    """
    global _secrets_dirty
    if isinstance(secret, str) and len(secret) > 5:
        _EXTRA_SECRETS.add(secret)
        _secrets_dirty = True


def _oauth_store_secrets() -> set[str]:
    """Read persisted token strings from ``~/.sakthai/oauth.json`` without importing auth/oauth."""
    path = sakthai_home() / "oauth.json"
    if not path.is_file():
        return set()
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError, TypeError):
        return set()
    if not isinstance(data, dict):
        return set()
    found: set[str] = set()
    for entry in data.values():
        if not isinstance(entry, dict):
            continue
        for field in ("access_token", "refresh_token"):
            val = entry.get(field)
            if isinstance(val, str) and len(val.strip()) > 5:
                found.add(val.strip())
    return found


def _get_exact_secrets() -> list[str]:
    """Retrieve the sorted list of exact secrets from cache or environment.

    Only rebuilds the list if _secrets_dirty is True or any of the tracked
    environment variables or ``oauth.json`` have changed since the last check.
    """
    global _secrets_dirty, _cached_exact_secrets_list, _cached_env_values, _cached_oauth_stat
    secret_keys = [
        "ANTHROPIC_API_KEY",
        "ANTHROPIC_AUTH_TOKEN",
        "CLAUDE_CODE_OAUTH_TOKEN",
        "GEMINI_API_KEY",
        "GOOGLE_API_KEY",
        "OPENAI_API_KEY",
        "OPENCODE_API_KEY",
        "SAKTHAI_GATEWAY_API_KEY",
        "TELEGRAM_BOT_TOKEN",
        "HF_TOKEN",
        "COMPOSIO_API_KEY",
        "AWS_ACCESS_KEY_ID",
        "AWS_SECRET_ACCESS_KEY",
        "GITHUB_TOKEN",
        "GITHUB_PAT",
        "STRIPE_API_KEY",
        "STRIPE_SECRET_KEY",
        "STRIPE_PUBLISHABLE_KEY",
        "TWILIO_AUTH_TOKEN",
        "TWILIO_API_KEY",
        "MS_GRAPH_CLIENT_SECRET",
        "MS_GRAPH_REFRESH_TOKEN",
        "MSGRAPH_CLIENT_SECRET",
        "SAKTHAI_GATEWAY_TOKEN",
        "SAKTHAI_GATEWAY_BEARER_TOKEN",
        "SAKTHAI_API_TOKEN",
        "SAKTHAI_RUNNER_SECRET",
        "SAKTHAI_RUNNER_TOKEN",
        "SAKTHAI_HF_WEBHOOK_SECRET",
        "SAKTHAI_DASHBOARD_TOKEN",
        "A2A_BUS_TOKEN",
        *(f"A2A_BUS_TOKEN_{name.upper()}" for name in PERSONA_NAMES),
        "FIGMA_ACCESS_TOKEN",
        "FIGMA_TOKEN",
        "LAUNCHDARKLY_SDK_KEY",
        "LD_SDK_KEY",
        "EDGE_CONFIG",
    ]

    env_changed = False
    for key in secret_keys:
        val = os.environ.get(key)
        if _cached_env_values.get(key) != val:
            _cached_env_values[key] = val
            env_changed = True

    oauth_path = sakthai_home() / "oauth.json"
    current_oauth_stat: tuple[Path, int, int] | None = None
    try:
        st = oauth_path.stat()
        current_oauth_stat = (oauth_path, st.st_mtime_ns, st.st_size)
    except OSError:
        current_oauth_stat = None
    oauth_changed = current_oauth_stat != _cached_oauth_stat
    if oauth_changed:
        _cached_oauth_stat = current_oauth_stat

    if _secrets_dirty or env_changed or oauth_changed:
        secrets = set(_EXTRA_SECRETS)
        secrets.update(_oauth_store_secrets())
        for val in _cached_env_values.values():
            if val:
                secrets.add(val)
        # Sort by length descending to ensure longer secrets (e.g. session tokens)
        # are redacted before their potential substrings (e.g. parts of keys).
        _cached_exact_secrets_list = sorted(
            [s for s in secrets if len(s) > 5], key=len, reverse=True
        )
        _secrets_dirty = False

    return _cached_exact_secrets_list


def redact_secrets(text: str) -> str:
    """Redact sensitive environment variable values and registered secrets from text."""
    if not isinstance(text, str) or not text:
        return text

    # First, redact PEM private key blocks. Skip if target header is not present.
    if "-----BEGIN" in text:
        text = _PRIVATE_KEY_RE.sub("[REDACTED PRIVATE KEY]", text)

    # Second, redact based on known exact values (highest precision).
    secrets = _get_exact_secrets()
    for val in secrets:
        if val in text:
            text = text.replace(val, "[REDACTED]")

    # Third, redact based on common patterns (defense-in-depth).
    text = _SECRET_RE.sub("[REDACTED]", text)

    # Fourth, redact credentials embedded in URLs (userinfo, secret-named query params).
    if "://" in text:
        text = _URL_CREDENTIALS_RE.sub("[REDACTED]@", text)
        text = _URL_QUERY_SECRET_RE.sub(r"\1[REDACTED]", text)

    return text
