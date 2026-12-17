"""Settings read once at startup."""

import os
from dataclasses import dataclass


@dataclass(frozen=True)
class Settings:
    db_path: str


settings = Settings(db_path=os.environ["PRODUCTS_DB"])
