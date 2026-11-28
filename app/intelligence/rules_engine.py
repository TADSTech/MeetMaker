"""Declarative YAML rules engine for MeetMaker profiles."""

from dataclasses import dataclass, field
import os
from pathlib import Path
import re
from typing import Any
import yaml


ENV_VAR_PATTERN = re.compile(r"\$\{([A-Za-z0-9_]+)\}")


def _expand_env_vars(value: Any) -> Any:
    """Recursively expand ${VAR} placeholders using environment variables."""
    if isinstance(value, str):
        return ENV_VAR_PATTERN.sub(lambda m: os.environ.get(m.group(1), ""), value)
    if isinstance(value, list):
        return [_expand_env_vars(item) for item in value]
    if isinstance(value, dict):
        return {k: _expand_env_vars(v) for k, v in value.items()}
    return value


@dataclass
class RuleMatch:
    """Represents a triggered rule match against transcript text."""

    phrase: str
    matched_text: str
    severity: str
    notification: bool
    context: str


@dataclass
class ProfileConfig:
    """Parsed meeting profile configuration."""

    profile: str
    description: str = ""
    mode: str = "record"
    identity: dict[str, Any] = field(default_factory=dict)
    triggers: list[dict[str, Any]] = field(default_factory=list)
    exit_conditions: list[dict[str, Any]] = field(default_factory=list)


class RulesEngine:
    """Loads global and profile YAML rules and evaluates transcript text."""

    def __init__(self, config_dir: Path) -> None:
        self.config_dir = config_dir
        self.profiles_dir = config_dir / "profiles"

    def load_global(self) -> dict[str, Any]:
        """Load config/global.yaml with safe defaults."""
        global_path = self.config_dir / "global.yaml"
        if not global_path.exists():
            return {"default_mode": "record", "default_profile": "general-meeting", "global_triggers": []}
        with global_path.open("r", encoding="utf-8") as fh:
            data = yaml.safe_load(fh) or {}
        return _expand_env_vars(data)

    def list_profiles(self) -> list[ProfileConfig]:
        """List all available YAML profiles."""
        if not self.profiles_dir.exists():
            return []
        profiles: list[ProfileConfig] = []
        for path in sorted(self.profiles_dir.glob("*.yaml")):
            profiles.append(self.load_profile(path.stem))
        return profiles

    def load_profile(self, profile_name: str) -> ProfileConfig:
        """Load a specific profile by name, falling back to defaults if missing."""
        profile_path = self.profiles_dir / f"{profile_name}.yaml"
        if not profile_path.exists():
            return ProfileConfig(profile=profile_name)
        with profile_path.open("r", encoding="utf-8") as fh:
            raw = yaml.safe_load(fh) or {}
        data = _expand_env_vars(raw)
        return ProfileConfig(
            profile=data.get("profile", profile_name),
            description=data.get("description", ""),
            mode=data.get("mode", "record"),
            identity=data.get("identity", {}) or {},
            triggers=data.get("triggers", []) or [],
            exit_conditions=data.get("exit_conditions", []) or [],
        )

    def save_profile_yaml(self, profile_name: str, yaml_content: str) -> ProfileConfig:
        """Validate and save a profile YAML file."""
        parsed = yaml.safe_load(yaml_content)
        if not isinstance(parsed, dict):
            raise ValueError("Profile YAML must be a mapping")
        self.profiles_dir.mkdir(parents=True, exist_ok=True)
        safe_name = re.sub(r"[^a-zA-Z0-9_-]", "", profile_name)
        if not safe_name:
            raise ValueError("Invalid profile name")
        target = self.profiles_dir / f"{safe_name}.yaml"
        target.write_text(yaml_content, encoding="utf-8")
        return self.load_profile(safe_name)

    def read_profile_yaml(self, profile_name: str) -> str:
        """Return raw YAML content for a profile."""
        safe_name = re.sub(r"[^a-zA-Z0-9_-]", "", profile_name)
        target = self.profiles_dir / f"{safe_name}.yaml"
        if not target.exists():
            raise FileNotFoundError(f"Profile '{safe_name}' not found")
        return target.read_text(encoding="utf-8")

    def evaluate_text(self, text: str, profile_name: str) -> list[RuleMatch]:
        """Evaluate transcript text against global and profile triggers."""
        if not text:
            return []

        global_cfg = self.load_global()
        profile_cfg = self.load_profile(profile_name)
        context_chars = int(global_cfg.get("notifications", {}).get("include_context_chars", 160))
        all_triggers = list(global_cfg.get("global_triggers", [])) + list(profile_cfg.triggers)

        matches: list[RuleMatch] = []
        seen_phrases: set[str] = set()

        for trigger in all_triggers:
            phrase = str(trigger.get("phrase", "")).strip()
            if not phrase:
                continue
            candidates = [phrase] + [str(v).strip() for v in trigger.get("variations", []) if str(v).strip()]
            for candidate in candidates:
                pattern = re.compile(rf"\b{re.escape(candidate)}\b", re.IGNORECASE)
                match = pattern.search(text)
                if match and phrase.lower() not in seen_phrases:
                    seen_phrases.add(phrase.lower())
                    start = max(0, match.start() - context_chars // 2)
                    end = min(len(text), match.end() + context_chars // 2)
                    snippet = text[start:end].strip()
                    if start > 0:
                        snippet = f"...{snippet}"
                    if end < len(text):
                        snippet = f"{snippet}..."
                    matches.append(
                        RuleMatch(
                            phrase=phrase,
                            matched_text=match.group(0),
                            severity=str(trigger.get("severity", "medium")),
                            notification=bool(trigger.get("notification", False)),
                            context=snippet,
                        )
                    )
                    break

        return matches
