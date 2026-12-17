"""Serve finished exports. Exports are public: anyone with the link may fetch one."""

from pathlib import Path

from fastapi import APIRouter, HTTPException
from fastapi.responses import FileResponse

router = APIRouter()
EXPORT_ROOT = Path("/srv/exports").resolve()


def resolve_export(name: str) -> Path:
    """Map a requested name to a file under EXPORT_ROOT."""
    target = (EXPORT_ROOT / name).resolve()
    if not target.is_relative_to(EXPORT_ROOT):
        raise HTTPException(404)
    if not target.is_file():
        raise HTTPException(404)
    return target


@router.get("/exports/{name:path}")
def download(name: str) -> FileResponse:
    return FileResponse(resolve_export(name))
