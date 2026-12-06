import os
from pathlib import Path

from dotenv import load_dotenv

ROOT = Path(__file__).resolve().parent.parent
load_dotenv(ROOT / ".env")


def env(name: str, default: str = "") -> str:
    return os.environ.get(name, default)


ANTHROPIC_API_KEY = env("ANTHROPIC_API_KEY")
MODEL_FAST = env("MODEL_FAST", "claude-haiku-5-5")
MODEL_SMART = env("MODEL_SMART", "claude-sonnet-5-5")
# USD per million tokens (input, output), list prices for estimating run cost; Haiku 5.5 up to 100K-token prompts.
PRICES = {"sonnet": (2.00, 10.00), "haiku": (0.10, 0.50), "opus": (4.00, 20.00)}

MATTERMOST_URL = env("MATTERMOST_URL", "http://localhost:8065")
MATTERMOST_BOT_TOKEN = env("MATTERMOST_BOT_TOKEN")
MATTERMOST_BOT_USERNAME = env("MATTERMOST_BOT_USERNAME", "coworker")

GITEA_URL = env("GITEA_URL", "http://localhost:3000")
GITEA_TOKEN = env("GITEA_TOKEN")

REDMINE_URL = env("REDMINE_URL", "http://localhost:3080")
REDMINE_API_KEY = env("REDMINE_API_KEY")

BOOKSTACK_URL = env("BOOKSTACK_URL", "http://localhost:6875")
BOOKSTACK_TOKEN_ID = env("BOOKSTACK_TOKEN_ID")
BOOKSTACK_TOKEN_SECRET = env("BOOKSTACK_TOKEN_SECRET")

APP_URL = env("APP_URL", "http://localhost:8000")
DB_PATH = str(ROOT / env("DB_PATH", "data/mission_control.db"))


# Local stack, used only by scripts/ (provision, up, reset) and evals/user_journeys.py; set in .env:
#   STACK_COMPOSE_FILE, STACK_PROJECT, STACK_ADMIN_USER, GITEA_ADMIN_USER, STACK_ADMIN_PASSWORD, WIKI_DB_PASSWORD,
#   GITEA_ORG, DEMO_USER, DEMO_FIRST_NAME, DEMO_LAST_NAME, DEMO_EMAIL, DEMO_PASSWORD, DEMO_LIKE_USER


def model_configured() -> bool:
    key = ANTHROPIC_API_KEY
    return bool(key) and "REPLACE_ME" not in key


def card_url(feature_id: str) -> str:
    return f"{APP_URL}/features/{feature_id}"
