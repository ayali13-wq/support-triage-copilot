"""Required settings (API keys and the Supabase project) read from environment variables."""
import os
import sys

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
             "Set them in this terminal window before running (see README, Setup):"]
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
