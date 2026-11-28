"""Declarative YAML rules and profile management endpoints."""

from dataclasses import asdict
from fastapi import APIRouter, Depends, HTTPException, status
from pydantic import BaseModel

from app.api.deps import verify_api_key
from app.config import Settings, get_settings
from app.intelligence.rules_engine import RulesEngine

router = APIRouter(prefix="/api/rules", tags=["rules"], dependencies=[Depends(verify_api_key)])


class SaveProfileRequest(BaseModel):
    yaml_content: str


@router.get("/profiles")
def list_profiles(settings: Settings = Depends(get_settings)):
    """List all configured meeting profiles."""
    engine = RulesEngine(settings.config_dir)
    return [asdict(p) for p in engine.list_profiles()]


@router.get("/profiles/{profile_name}")
def get_profile(profile_name: str, settings: Settings = Depends(get_settings)):
    """Get parsed config and raw YAML for a specific profile."""
    engine = RulesEngine(settings.config_dir)
    try:
        raw_yaml = engine.read_profile_yaml(profile_name)
        parsed = engine.load_profile(profile_name)
        return {"profile": asdict(parsed), "yaml_content": raw_yaml}
    except FileNotFoundError as exc:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail=str(exc)) from exc


@router.put("/profiles/{profile_name}")
def update_profile(
    profile_name: str,
    payload: SaveProfileRequest,
    settings: Settings = Depends(get_settings),
):
    """Validate and update a profile's YAML configuration."""
    engine = RulesEngine(settings.config_dir)
    try:
        updated = engine.save_profile_yaml(profile_name, payload.yaml_content)
        return {"profile": asdict(updated), "yaml_content": payload.yaml_content}
    except Exception as exc:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail=str(exc)) from exc
