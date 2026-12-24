import os
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
DATA = Path(os.environ.get("TENK_DATA", ROOT / "data"))


def _env_file() -> None:
    path = ROOT / ".env"
    if not path.exists():
        return
    for line in path.read_text().splitlines():
        key, sep, value = line.partition("=")
        if sep and value.strip() and not key.lstrip().startswith("#"):
            os.environ.setdefault(key.strip(), value.strip().strip("\"'"))


_env_file()
DATABASE_URL = os.environ.get("TENK_DATABASE_URL", "postgresql://tenk:tenk@127.0.0.1:5544/tenk")
EMBED_MODEL = "BAAI/bge-small-en-v1.5"


def user_agent() -> str:
    value = os.environ.get("TENK_USER_AGENT", "")
    if "@" not in value:
        raise SystemExit("Set TENK_USER_AGENT to a name and an email. The SEC requires a contact.")
    return value
