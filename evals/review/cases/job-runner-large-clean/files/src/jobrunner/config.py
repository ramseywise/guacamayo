"""Load and validate the job runner's TOML config."""

from __future__ import annotations

import re
import shlex
import tomllib
from dataclasses import dataclass
from pathlib import Path

NAME_PATTERN = re.compile(r"^[a-z][a-z0-9_-]{0,63}$")
DEFAULT_TIMEOUT_SECONDS = 600.0
DEFAULT_MAX_LOCK_AGE_SECONDS = 3600.0


class ConfigError(Exception):
    """The config file is missing, unreadable or invalid."""


class UnknownJob(ConfigError):
    """A job name that is not in the config."""


@dataclass(frozen=True)
class Job:
    name: str
    command: str
    args: tuple[str, ...]
    output: Path
    timeout_seconds: float


@dataclass(frozen=True)
class Config:
    state_dir: Path
    max_lock_age_seconds: float
    jobs: dict[str, Job]

    def job(self, name: str) -> Job:
        try:
            return self.jobs[name]
        except KeyError:
            known = ", ".join(sorted(self.jobs)) or "none"
            raise UnknownJob(f"unknown job {name!r} (configured: {known})") from None


def _positive_number(raw: dict, key: str, default: float, where: str) -> float:
    value = raw.get(key, default)
    if isinstance(value, bool) or not isinstance(value, (int, float)) or value <= 0:
        raise ConfigError(f"{where}: {key} must be a positive number")
    return float(value)


def _parse_job(name: str, raw: object, base: Path) -> Job:
    if not NAME_PATTERN.match(name):
        raise ConfigError(f"job name {name!r} must match {NAME_PATTERN.pattern}")
    if not isinstance(raw, dict):
        raise ConfigError(f"job {name}: expected a table")
    where = f"job {name}"
    command = raw.get("command")
    if not isinstance(command, str) or not command.strip():
        raise ConfigError(f"{where}: command must be a non-empty string")
    try:
        shlex.split(command)
    except ValueError as exc:
        raise ConfigError(f"{where}: command cannot be parsed: {exc}") from exc
    args = raw.get("args", [])
    if not isinstance(args, list) or not all(isinstance(a, str) for a in args):
        raise ConfigError(f"{where}: args must be a list of strings")
    output = raw.get("output")
    if not isinstance(output, str) or not output:
        raise ConfigError(f"{where}: output must be a non-empty path")
    return Job(
        name=name,
        command=command,
        args=tuple(args),
        output=base / output,
        timeout_seconds=_positive_number(raw, "timeout_seconds", DEFAULT_TIMEOUT_SECONDS, where),
    )


def load(path: Path) -> Config:
    try:
        raw = tomllib.loads(path.read_text(encoding="utf-8"))
    except OSError as exc:
        raise ConfigError(f"cannot read {path}: {exc.strerror or exc}") from exc
    except tomllib.TOMLDecodeError as exc:
        raise ConfigError(f"{path} is not valid TOML: {exc}") from exc
    base = path.parent
    state_dir = raw.get("state_dir", "state")
    if not isinstance(state_dir, str) or not state_dir:
        raise ConfigError("state_dir must be a non-empty path")
    jobs_raw = raw.get("jobs", {})
    if not isinstance(jobs_raw, dict):
        raise ConfigError("jobs must be a table of tables")
    max_lock_age = _positive_number(
        raw, "max_lock_age_seconds", DEFAULT_MAX_LOCK_AGE_SECONDS, "config"
    )
    jobs = {name: _parse_job(name, body, base) for name, body in jobs_raw.items()}
    for job in jobs.values():
        if job.timeout_seconds >= max_lock_age:
            raise ConfigError(
                f"job {job.name}: timeout_seconds must be less than max_lock_age_seconds"
            )
    return Config(state_dir=base / state_dir, max_lock_age_seconds=max_lock_age, jobs=jobs)
