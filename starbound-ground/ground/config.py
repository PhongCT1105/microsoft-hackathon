"""Runtime configuration, read from the environment or a local .env file."""

from __future__ import annotations

import os
from dataclasses import dataclass
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent


def _load_dotenv(path: Path) -> None:
    """Minimal .env loader: KEY=VALUE lines, no overriding of real env vars."""
    if not path.exists():
        return
    for line in path.read_text().splitlines():
        line = line.strip()
        if not line or line.startswith("#") or "=" not in line:
            continue
        key, _, value = line.partition("=")
        os.environ.setdefault(key.strip(), value.strip().strip('"').strip("'"))


_load_dotenv(ROOT / ".env")


@dataclass(frozen=True)
class Config:
    api_url: str
    token: str | None
    db_path: Path

    @property
    def ws_url(self) -> str:
        if self.api_url.startswith("https://"):
            return "wss://" + self.api_url[len("https://") :]
        if self.api_url.startswith("http://"):
            return "ws://" + self.api_url[len("http://") :]
        return self.api_url


def load_config() -> Config:
    return Config(
        api_url=os.getenv("SPACERACE_API_URL", "https://space-race.durableintel.com").rstrip("/"),
        token=os.getenv("SPACERACE_API_TOKEN") or None,
        db_path=Path(os.getenv("GROUND_DB", str(ROOT / "data" / "ground.db"))),
    )
