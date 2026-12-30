# Telegram bot behavior

How the Telegram bot (`personas/sakthai/telegram/bot.py`) turns a chat message
into an agent run. For setup and the launch environment, see
[`personas/sakthai/telegram/README.md`](../personas/sakthai/telegram/README.md).

Start it with `sakthai serve telegram` (or `sakthai telegram serve`). It polls
Telegram and runs `run_agent()` in-process; there is no separate worker.

## Who may use it

Every handler checks the sender against `TELEGRAM_ALLOWED_USER_IDS` (comma,
space or newline separated; entries that are not integers are ignored). A user
who is not on the list gets one refusal and the agent never runs. **An empty or
unset list refuses everyone.** The bot answers in private chats only: messages in
groups and channels are ignored without a reply, even from an allowed user, because
everyone there would read the answer. Messages that are not plain text (photos, stickers)
are ignored.

## Commands

| Command | Effect |
|---|---|
| `/start`, `/help` | Welcome text, command list. |
| `/model <name>` (`/m`) | Use `<name>` for this chat, if it is allowed. |
| `/models` | List the allowed models. |
| `/persona <name>` (`/agent`) | Set this chat's persona label (see the limitation below). |
| `/status` | Show this chat's model and persona. |
| `/workflows` | List installed workflow skills. |
| `/workflow <name>` | Run one skill through the agent loop. |
| any other text | Run it as the task. |

`/model` and `/persona` change only the one chat, and only until the bot
restarts: the settings live in memory (`application.bot_data`), not on disk.
`/model` accepts only the models in `TELEGRAM_ALLOWED_MODELS` (comma separated),
or the bot's recommended models when that is unset. Include the bot's own default
model in the list, or a chat that switches away cannot switch back until a restart.

`/persona` is for admins: the users in `TELEGRAM_ADMIN_USER_IDS`, who must also be
on the allowed list. When that is unset, only the sole user of a single-user bot
may switch; a bot with several users refuses everyone.

### `/persona` does not switch persona

`/persona sakking` prepends `Active Persona: Sakking` to the system prompt and
nothing else. The run does not get that persona's `SOUL.md`, skill overlay,
memory shard or MCP config. Which persona the bot really runs as is decided at
launch (`SAKTHAI_PERSONA`, `SAKTHAI_SYSTEM_PROMPT_FILE`). Use `sakthai run
--persona` or `sakthai chat --persona` for a full persona.

## What one message does

1. **Authorize.** Refuse if the sender is not allowed.
2. **Find the chat session.** One `TelegramSession` per chat ID (the user ID
   when there is no chat), holding the model, the persona label, a run lock and
   an OpenCode session ID.
3. **Resolve settings.** Provider, default model and system prompt come from the
   launch environment; the chat's `/model` wins over the default model.
4. **Queue.** If a run for this chat is already in progress, reply "Still
   working on your previous message; I'll get to this one next." and wait.
   Runs for one chat go one at a time, so two quick messages never open the same
   database together. Different chats run in parallel.
5. **Run in a worker thread.** The chat's `MemoryStore` is opened *inside* the
   worker thread, because SQLite connections cannot cross threads, and closed
   when the run ends. The run is capped at `DEFAULT_UNATTENDED_MAX_SECONDS`
   (300 s) so a stuck run frees the worker.
6. **Reply** with the agent's text.

Each chat has its own memory database, at `~/.sakthai/telegram/<chat_id>/memory.db`
(under `SAKTHAI_HOME` when set). The bot does not pass earlier messages back
as history; continuity comes from that memory, not from the chat transcript (and not at all when `SAKTHAI_STATELESS` is set).

## Errors

| Cause | What the user sees | What is logged |
|---|---|---|
| `AgentError` (budget exhausted, bad credentials, …) | `Sorry, that request could not finish: <reason>` | nothing extra |
| `sqlite3.OperationalError` (lock, unwritable shard, failed migration) | "Sorry, the memory database is unavailable right now. Please try again." | the traceback, with the chat ID |

The database error text is kept out of the reply on purpose: it can contain
file paths.

## OpenCode session ID

When the provider is OpenCode, each chat sends its own `x-opencode-session`
value, so two chats never share server-side history. Setting
`SAKTHAI_OPENCODE_SESSION` overrides this for the whole process: every chat then
shares that one ID.

## Related

- [`human-reach-runbook.md`](human-reach-runbook.md): what the agents do when Beer may not be okay, including the outbound `send_telegram_message` tool (separate from this bot).
- `tests/test_telegram_bot.py`: the behavior above is pinned by these tests.
