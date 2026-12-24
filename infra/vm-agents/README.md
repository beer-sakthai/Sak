# VM Agent Deployment

This directory contains assets for deploying the six Sak Family Telegram agents on a Linux VM. The deployment uses `systemd` user services, with one service instance per agent, managed by a single templated unit file.

## Architecture

The goal is a clean, repeatable, and robust deployment.

- **`systemd` User Services**: Each agent runs as its own `systemd` service under the user account (`systemctl --user`). This allows the agents to start on user login and be managed without root privileges.
- **Templated Service Unit**: A single file, `systemd/sakthai-telegram@.service`, serves as a template for all six agents. When you enable `sakthai-telegram@sakking.service`, `systemd` automatically substitutes `%i` with `sakking`.
- **Per-Agent Configuration**: The templated service loads a common environment file (`common.env`) for shared settings (like the model API base URL) and an agent-specific file (`<agent_name>.env`) for unique settings like the Telegram bot token. This keeps secrets and configurations cleanly separated.
- **Bootstrap Script**: The `scripts/setup_vm_telegram_agents.py` script is a command-line helper that gathers all necessary credentials and generates the complete set of `.env` files and a copy of the `systemd` unit, creating a self-contained deployment bundle.

- **Memory**: Each container mounts only its own agent's directory, `~/.sakthai/<agent>`, and the unit sets `SAKTHAI_HOME` to it. Bundles made before 2026-12-22 pointed all six agents at `~/.sakthai`. To keep chat memory from one of those, stop the services and copy it before you install the new unit: `mkdir -p ~/.sakthai/<agent> && cp -a ~/.sakthai/telegram ~/.sakthai/<agent>/`.
- **User**: The container runs as the VM user, not as root. Older units ran as root, so the files they wrote belong to root and the agent cannot open them. Before you install the new unit, stop the services and take the files back: `sudo chown -R "$(id -u):$(id -g)" ~/.sakthai`. Do this before the memory copy above.
- **Key Vault launcher**: `sakthai-agent-run.sh` runs an agent without Docker and reads its secrets from Azure Key Vault. It needs `~/.config/sak-family-agents/vm.env` (see `env-templates/vm.env.example`) and stops with an error without it.

## Deployment Flow

Follow these steps on the target VM to deploy the agents.

### Prerequisites

- A Linux VM with `systemd`.
- The `Sak` repository cloned, typically to `~/Sak`.
- Python 3.11+ and `uv` installed.
- A Python virtual environment created and dependencies installed (`uv sync`).
- API keys and Telegram bot tokens for all six agents.

### Step 1: Generate the Deployment Bundle

Run the `setup_vm_telegram_agents.py` script to create a directory containing all necessary configuration files. Paths and settings are flags. Each secret comes from its environment variable (`OPENAI_API_KEY`, `<AGENT>_TELEGRAM_BOT_TOKEN`, e.g. `SAKKING_TELEGRAM_BOT_TOKEN`), and the script prompts, without echo, for any that is unset. Don't pass secrets as flags: a flag's value shows up in `ps` for every local user and in your shell history. The `--openai-api-key` and `--<agent>-telegram-bot-token` flags still work, but only for compatibility.

**Example Command:**

```bash
# Ensure you are in the repository root
# Replace placeholders with your actual paths

uv run python scripts/setup_vm_telegram_agents.py \
  --repo-root ~/Sak \
  --target-dir ~/sak-family-agents-deployment \
  --openai-base-url "https://api.openai.com/v1" \
  --telegram-allowed-user-ids "123456789" \
  --shared-sakthai-home ~/.sakthai
# Prompts for the OpenAI key and the six bot tokens unless they are exported.
```

This command will create a `~/sak-family-agents-deployment` directory with the following structure:

```
sak-family-agents-deployment/
├── config/
│   ├── common.env
│   ├── sakking.env
│   ├── sakthai.env
│   ├── saksee.env
│   ├── saksit.env
│   ├── saktan.env
│   └── sakjules.env
└── systemd/
    └── sakthai-telegram@.service
```

### Step 2: Install Configuration and Service Files

Copy the generated files to the standard locations for user-level configuration and `systemd` units.

```bash
# Create destination directories if they don't exist
mkdir -p -m 700 ~/.config/sak-family-agents
mkdir -p ~/.config/systemd/user

# Copy the environment files. They hold the API key and bot tokens, so they
# stay owner-only: the script writes them 0600, and install -m 600 keeps it so.
install -m 600 ~/sak-family-agents-deployment/config/*.env ~/.config/sak-family-agents/

# Copy the systemd service file
cp ~/sak-family-agents-deployment/systemd/sakthai-telegram@.service ~/.config/systemd/user/
```

### Step 3 (recommended): Pin the Image

If the `sak` package is private, first run `docker login ghcr.io` on the VM with a token that has only `read:packages`.

By default each start pulls `ghcr.io/beer-sakthai/sak:stable`, so whoever can push that tag chooses what runs with your bot tokens. To choose it yourself, pin the digest of an image you have checked:

```bash
docker pull ghcr.io/beer-sakthai/sak:stable
digest=$(docker inspect --format '{{index .RepoDigests 0}}' ghcr.io/beer-sakthai/sak:stable)
echo "IMAGE_NAME=$digest" > ~/.config/sak-family-agents/image.env
```

A pinned VM no longer follows deploys from `main` or rollbacks. Repeat these commands and restart the services to update, or delete `image.env` to follow `:stable` again.

Each container also runs without Linux capabilities and is limited to 256 processes and 1 GB of memory. An agent that goes over the memory limit is killed and restarted.

### Step 4: Enable and Start the Agent Services

Reload the `systemd` user daemon to make it aware of the new service file. Then, enable and start a service for each agent.

```bash
# Reload the systemd user daemon
systemctl --user daemon-reload

# Enable and start each agent service
systemctl --user enable --now sakthai-telegram@sakking.service
systemctl --user enable --now sakthai-telegram@sakthai.service
systemctl --user enable --now sakthai-telegram@saksee.service
systemctl --user enable --now sakthai-telegram@saksit.service
systemctl --user enable --now sakthai-telegram@saktan.service
systemctl --user enable --now sakthai-telegram@sakjules.service
```

The `enable --now` command both starts the service immediately and ensures it starts automatically on future logins.

### Step 5: Verify the Services

An automated script is provided to check the status of all six agent services. Run it from the repository root:

```bash
uv run python scripts/verify_vm_telegram_agents.py
```

This script will report if each service is active and show the last few log entries for each.

For more detailed manual checks, you can use the following commands:

```bash
# Check the status of a specific agent
systemctl --user status sakthai-telegram@sakking.service

# List all running agent units
systemctl --user list-units "sakthai-telegram@*.service"

# Tail the logs for a specific agent
journalctl --user -u sakthai-telegram@saktan.service -f
```

At this point, all six agents should be running and responsive on Telegram.
