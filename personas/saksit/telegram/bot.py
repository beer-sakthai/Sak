"""Telegram gateway for the SakThai agent loop."""

from __future__ import annotations

import asyncio
import logging
import os
import sqlite3
import uuid
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

from telegram import Update
from telegram.ext import ApplicationBuilder, CommandHandler, ContextTypes, MessageHandler, filters

from ..agent.loop import DEFAULT_UNATTENDED_MAX_SECONDS, AgentError, run_agent
from ..agent.providers import opencode_session
from ..config import (
    sakthai_default_model,
    sakthai_default_provider,
    sakthai_fast_mode,
    sakthai_system_prompt_prefix,
    sakthai_with_skills,
    telegram_admin_user_ids,
    telegram_allowed_models,
    telegram_allowed_user_ids,
    telegram_bot_token,
    telegram_session_db_path,
)
from ..memory.store import MemoryStore
from . import workflow_executor

logging.basicConfig(
    format="%(asctime)s - %(name)s - %(levelname)s - %(message)s",
    level=logging.INFO,
)

# httpx logs every request URL at INFO, and the Bot API URL contains the token.
logging.getLogger("httpx").setLevel(logging.WARNING)

logger = logging.getLogger(__name__)

SUPPORTED_PERSONAS = ("sakthai", "sakking", "saktan", "saksee", "saksit", "sakjules")
RECOMMENDED_MODELS = (
    "huggingface/Kimi-K2-Instruct",
    "gemini-4-neon",
    "gemini-4-carbon",
    "gemini-4-hydrogen",
    "ollama/qwen2.5-coder",
    "ollama/sakthai",
    "gpt-4o",
)


# One running message plus four waiting ones per chat; later ones are refused.
MAX_PENDING_MESSAGES = 5


@dataclass
class TelegramSession:
    """Per-chat persistent state for the Telegram bot."""

    db_path: Path
    model: str | None = None
    persona: str | None = None
    # Serializes runs per chat: two quick messages must not open the same DB at once.
    run_lock: asyncio.Lock = field(default_factory=asyncio.Lock)
    # Messages running or waiting for run_lock.
    pending: int = 0
    # One OpenCode server-side session per chat, so chats never share history.
    opencode_session_id: str = field(default_factory=lambda: str(uuid.uuid4()))


def _env_bool(name: str, default: bool = False) -> bool:
    value = os.environ.get(name)
    if value is None:
        return default
    return value.strip().lower() in {"1", "true", "yes", "on"}


def _ensure_main_thread_event_loop() -> None:
    """Register a current event loop for python-telegram-bot startup."""
    asyncio.set_event_loop(asyncio.new_event_loop())


def _is_authorized(user_id: int | None) -> bool:
    allowed = telegram_allowed_user_ids()
    return user_id is not None and user_id in allowed


def _is_admin(user_id: int | None) -> bool:
    """Return whether an allowlisted user may switch the bot's persona.

    Without ``TELEGRAM_ADMIN_USER_IDS`` only the sole user of a single-user bot
    qualifies, so a shared bot stays closed until an admin is named.
    """
    admins = telegram_admin_user_ids()
    if admins is not None:
        return user_id is not None and user_id in admins
    return user_id is not None and set(telegram_allowed_user_ids()) == {user_id}


def _allowed_models() -> tuple[str, ...]:
    """Return the models ``/model`` accepts."""
    return telegram_allowed_models() or RECOMMENDED_MODELS


def _session_key(chat_id: int | None, user_id: int | None) -> int | None:
    return chat_id if chat_id is not None else user_id


def _get_chat_session(context: ContextTypes.DEFAULT_TYPE, chat_id: int) -> TelegramSession:
    sessions = context.application.bot_data.setdefault("telegram_sessions", {})
    session = sessions.get(chat_id)
    if session is None:
        db_path = telegram_session_db_path(chat_id)
        session = TelegramSession(db_path=db_path)
        sessions[chat_id] = session
    return session


async def _reply_with_agent_result(
    update: Update,
    context: ContextTypes.DEFAULT_TYPE,
    task: str,
    *,
    skills: tuple[str, ...] = (),
) -> None:
    if update.message is None:
        return
    user = update.effective_user
    chat = getattr(update, "effective_chat", None)
    if not _is_authorized(user.id if user else None):
        await update.message.reply_text("Sorry, you are not authorized to use this bot.")
        return
    if chat is None:
        await update.message.reply_text("Sorry, I could not determine the chat session.")
        return

    session_id = _session_key(getattr(chat, "id", None), user.id if user else None)
    if session_id is None:
        await update.message.reply_text("Sorry, I could not determine the chat session.")
        return

    session = _get_chat_session(context, session_id)
    provider = sakthai_default_provider()
    model = session.model or sakthai_default_model() or "huggingface/Kimi-K2-Instruct"
    system_prompt_prefix = sakthai_system_prompt_prefix() or ""

    if session.persona:
        system_prompt_prefix = (
            f"Active Persona: {session.persona.capitalize()}\n" + system_prompt_prefix
        )

    combined_skills = tuple(skills) + tuple(sakthai_with_skills())

    def _run_in_worker() -> Any:
        # sqlite3 connections are bound to the thread that opened them, so the
        # chat's store is opened here, inside the worker thread, not on the
        # event-loop thread that dispatched the update.
        with (
            MemoryStore(session.db_path) as store,
            opencode_session(session.opencode_session_id),
        ):
            return run_agent(
                task,
                store=store,
                skills=list(combined_skills),
                provider=provider,
                model=model,
                fast=sakthai_fast_mode(),
                stateless=_env_bool("SAKTHAI_STATELESS", False),
                system_prompt_prefix=system_prompt_prefix,
                persona=session.persona,
                # Nobody watches a Telegram run; bound it so a stuck one frees the worker.
                max_seconds=DEFAULT_UNATTENDED_MAX_SECONDS,
            )

    # run_agent is a long, synchronous LLM round-trip; run it in a worker
    # thread so the polling loop keeps serving other chats meanwhile.
    if session.pending >= MAX_PENDING_MESSAGES:
        await update.message.reply_text(
            "Too many messages are waiting. Please send this one again later."
        )
        return
    session.pending += 1
    try:
        if session.run_lock.locked():
            await update.message.reply_text(
                "Still working on your previous message; I'll get to this one next."
            )
        async with session.run_lock:
            result = await asyncio.to_thread(_run_in_worker)
    except AgentError as exc:
        await update.message.reply_text(f"Sorry, that request could not finish: {exc}")
        return
    except sqlite3.OperationalError:
        # Lock contention, an unwritable shard or a failed migration: the user
        # gets a generic reply, the operator gets the traceback.
        logger.exception("Memory database error for chat %s", session_id)
        await update.message.reply_text(
            "Sorry, the memory database is unavailable right now. Please try again."
        )
        return
    except Exception:
        logger.exception("Unexpected error handling Telegram message for chat %s", session_id)
        await update.message.reply_text(
            "Sorry, an unexpected error occurred while processing your request. Please try again."
        )
        return
    finally:
        session.pending -= 1
    # Telegram rejects empty messages and anything over 4096 UTF-16 units.
    text = result.text.strip() or "(The agent returned no text.)"
    for start in range(0, len(text), 2048):
        await update.message.reply_text(text[start : start + 2048])


async def start(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    """Send a welcome message when the /start command is issued."""
    if update.message is None:
        return
    user = update.effective_user
    if not _is_authorized(user.id if user else None):
        await update.message.reply_text("Sorry, you are not authorized to use this bot.")
        return
    await update.message.reply_text(
        "Welcome to the Sak bot.\n"
        "• Send any message to chat with the agent.\n"
        "• Use /model <name> to pick a model dynamically.\n"
        "• Use /persona <name> to switch agent persona (admins only).\n"
        "• Use /models to list available models.\n"
        "• Use /status to check current session settings.\n"
        "• Use /workflow <name> to run a specific skill."
    )


async def set_model(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    """Dynamically set the active LLM model for this chat session."""
    if update.message is None:
        return
    user = update.effective_user
    if not _is_authorized(user.id if user else None):
        await update.message.reply_text("Sorry, you are not authorized to use this bot.")
        return
    if not context.args:
        await update.message.reply_text(
            "Please specify a model name. Example: /model gemini-4-neon\n"
            "Use /models to see the allowed models."
        )
        return

    chosen_model = context.args[0].strip()
    allowed_models = _allowed_models()
    if chosen_model not in allowed_models:
        await update.message.reply_text(
            f"Model '{chosen_model}' is not permitted. Allowed models: {', '.join(allowed_models)}"
        )
        return

    session_id = _session_key(update.effective_chat.id if update.effective_chat else None, user.id)
    session = _get_chat_session(context, session_id)
    session.model = chosen_model

    await update.message.reply_text(f"🤖 Model set to '{chosen_model}' for this chat session.")


async def set_persona(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    """Dynamically set the active agent persona for this chat session."""
    if update.message is None:
        return
    user = update.effective_user
    if not _is_authorized(user.id if user else None):
        await update.message.reply_text("Sorry, you are not authorized to use this bot.")
        return
    if not _is_admin(user.id if user else None):
        await update.message.reply_text("Persona switching is restricted to bot admins.")
        return
    if not context.args:
        await update.message.reply_text(
            f"Please specify a persona name. Choose from: {', '.join(SUPPORTED_PERSONAS)}\n"
            "Example: /persona sakking"
        )
        return

    chosen_persona = context.args[0].strip().lower()
    if chosen_persona not in SUPPORTED_PERSONAS:
        await update.message.reply_text(
            f"Unknown persona '{chosen_persona}'. Available options: {', '.join(SUPPORTED_PERSONAS)}"
        )
        return

    session_id = _session_key(update.effective_chat.id if update.effective_chat else None, user.id)
    session = _get_chat_session(context, session_id)
    session.persona = chosen_persona

    await update.message.reply_text(
        f"👑 Persona set to '{chosen_persona.capitalize()}' for this chat session."
    )


async def list_models(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    """List the models /model accepts."""
    if update.message is None:
        return
    user = update.effective_user
    if not _is_authorized(user.id if user else None):
        await update.message.reply_text("Sorry, you are not authorized to use this bot.")
        return

    msg = "Available & Recommended Models:\n" + "\n".join(f"• `{m}`" for m in _allowed_models())
    msg += "\n\nTo pick one: `/model <model-name>`"
    await update.message.reply_text(msg, parse_mode="Markdown")


async def session_status(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    """Show current session settings (active model and persona)."""
    if update.message is None:
        return
    user = update.effective_user
    if not _is_authorized(user.id if user else None):
        await update.message.reply_text("Sorry, you are not authorized to use this bot.")
        return

    session_id = _session_key(update.effective_chat.id if update.effective_chat else None, user.id)
    session = _get_chat_session(context, session_id)

    current_model = (
        session.model or sakthai_default_model() or "huggingface/Kimi-K2-Instruct (default)"
    )
    current_persona = session.persona.capitalize() if session.persona else "SakThai (default)"

    msg = (
        f"⚙️ Chat Session Settings\n"
        f"• Active Model: {current_model}\n"
        f"• Active Persona: {current_persona}\n\n"
        f"Use /model <name> or /persona <name> to change at any time."
    )
    await update.message.reply_text(msg)


async def workflow(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    """Run one workflow skill through the main agent loop."""
    if update.message is None:
        return
    user = update.effective_user
    if not _is_authorized(user.id if user else None):
        await update.message.reply_text("Sorry, you are not authorized to use this bot.")
        return

    if not context.args:
        await update.message.reply_text(
            "Please specify a workflow to run. Usage: /workflow <workflow_name>"
        )
        return

    workflow_name = context.args[0]
    available_workflows = workflow_executor.get_available_workflows()
    if workflow_name not in available_workflows:
        if available_workflows:
            await update.message.reply_text(
                "Workflow not found. Available workflows are: " + ", ".join(available_workflows)
            )
        else:
            await update.message.reply_text("Workflow not found. No workflows are installed.")
        return

    await update.message.reply_text(f"Executing workflow: {workflow_name}")
    await _reply_with_agent_result(
        update,
        context,
        f"Execute the {workflow_name} skill and report the result.",
        skills=(workflow_name,),
    )


async def handle_text(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    """Run the main agent loop for free-form text messages."""
    message = getattr(update.message, "text", "") if update.message else ""
    if not message:
        return
    await _reply_with_agent_result(update, context, message)


async def workflows(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    """List the available workflows."""
    if update.message is None:
        return
    user = update.effective_user
    if not _is_authorized(user.id if user else None):
        await update.message.reply_text("Sorry, you are not authorized to use this bot.")
        return

    available_workflows = workflow_executor.get_available_workflows()
    if available_workflows:
        message = "Available workflows:\n" + "\n".join(f"- {name}" for name in available_workflows)
    else:
        message = "No workflows found."
    await update.message.reply_text(message)


async def help_command(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    """Display instructions on how to use the bot."""
    if update.message is None:
        return
    user = update.effective_user
    if not _is_authorized(user.id if user else None):
        await update.message.reply_text("Sorry, you are not authorized to use this bot.")
        return
    await update.message.reply_text(
        "You can use the following commands:\n"
        "/start - Start interacting with the bot\n"
        "/model <name> - Dynamically switch the LLM model for this chat\n"
        "/persona <name> - Switch active agent persona, admins only (sakthai, sakking, saktan, saksee, saksit, sakjules)\n"
        "/models - List the allowed models\n"
        "/status - Check current active model & persona\n"
        "/workflows - List available workflows\n"
        "/workflow <name> - Execute a specific workflow\n"
        "/help - Display this help message"
    )


async def ignore_non_private(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    """Drop updates from groups and channels, where everyone would read the reply."""


def main() -> None:
    """Start the bot."""
    token = telegram_bot_token()
    if not token:
        raise ValueError("TELEGRAM_BOT_TOKEN environment variable not set!")

    _ensure_main_thread_event_loop()
    application = ApplicationBuilder().token(token).concurrent_updates(True).build()

    # First match wins, so this keeps every handler below private-chat only.
    application.add_handler(MessageHandler(~filters.ChatType.PRIVATE, ignore_non_private))
    application.add_handler(CommandHandler("start", start))
    application.add_handler(CommandHandler("model", set_model))
    application.add_handler(CommandHandler("m", set_model))
    application.add_handler(CommandHandler("persona", set_persona))
    application.add_handler(CommandHandler("agent", set_persona))
    application.add_handler(CommandHandler("models", list_models))
    application.add_handler(CommandHandler("status", session_status))
    application.add_handler(CommandHandler("workflow", workflow))
    application.add_handler(CommandHandler("workflows", workflows))
    application.add_handler(CommandHandler("help", help_command))
    application.add_handler(MessageHandler(filters.TEXT & ~filters.COMMAND, handle_text))

    application.run_polling()


if __name__ == "__main__":
    main()
