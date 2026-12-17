"""Required settings (API keys and the Supabase project).

They are read from environment variables. A `.env` file in the project folder (copy `.env.example`)
is loaded first, so the keys need to be written only once; a variable already set in the terminal wins.
"""
import os
import sys
from pathlib import Path

ENV_FILE = Path(__file__).resolve().parent.parent / ".env"


def load_env_file(path=ENV_FILE):
    """Put NAME=value lines from .env into os.environ (no override; empty values are skipped)."""
    if not path.is_file():
        return
    for line in path.read_text(encoding="utf-8-sig").splitlines():
        line = line.strip()
        if not line or line.startswith("#") or "=" not in line:
            continue
        name, value = line.split("=", 1)
        name, value = name.strip(), value.strip().strip('"').strip("'")
        if name and value and not os.environ.get(name):
            os.environ[name] = value


load_env_file()

HOW_TO_SET = {
    "GEMINI_API_KEY": "a Google AI Studio key (https://aistudio.google.com/apikey)",
    "SUPABASE_URL": "your Supabase project URL (Project Settings > API), e.g. https://xxxx.supabase.co",
    "SUPABASE_KEY": "your Supabase project API key (Project Settings > API)",
}
ALL = tuple(HOW_TO_SET)


class MissingSettingError(RuntimeError):
    pass


def message(names):
    lines = ["Missing setting(s): " + ", ".join(names) + ".",
             "Write them in the .env file in the project folder (copy .env.example), or set them",
             "in this terminal window (see README, Setup):"]
    for name in names:
        lines.append(f'  $env:{name} = "..."    # {HOW_TO_SET.get(name, "")}')
    lines.append("On Linux/macOS use: export NAME=\"...\"")
    return "\n".join(lines)


def require(name):
    """Return the value of a required setting, or raise a clear error if it is not set."""
    value = os.environ.get(name, "").strip()
    if not value:
        raise MissingSettingError(message([name]))
    return value


def check_or_exit(names=ALL):
    """For command-line entry points: stop with setup instructions if a setting is missing."""
    missing = [n for n in names if not os.environ.get(n, "").strip()]
    if missing:
        sys.exit(message(missing))
