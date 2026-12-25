import asyncio
from pathlib import Path

from fastapi import APIRouter, File, HTTPException, UploadFile
from fastapi.responses import FileResponse

from .. import trash
from ..file_extract import MAX_UPLOAD_BYTES, extract_text_from_bytes
from ..tools import list_workspace_files, safe_workspace_path, save_upload
from .common import errors_as

router = APIRouter()


async def _read_upload(file: UploadFile) -> bytes:
    data = await file.read(MAX_UPLOAD_BYTES + 1)
    if len(data) > MAX_UPLOAD_BYTES:
        limit_mb = MAX_UPLOAD_BYTES // (1024 * 1024)
        raise HTTPException(status_code=413, detail=f"File exceeds {limit_mb} MB upload limit")
    return data


def _workspace_file_or_404(file_path: str) -> Path:
    with errors_as({ValueError: 400}):
        target = safe_workspace_path(file_path)
    if not target.exists() or not target.is_file():
        raise HTTPException(status_code=404, detail="File not found")
    return target


@router.post("/api/attachments/extract")
async def api_extract_attachment(file: UploadFile = File(...)):
    data = await _read_upload(file)
    with errors_as({ValueError: 400, RuntimeError: 500}):
        return await asyncio.to_thread(extract_text_from_bytes, file.filename or "file.txt", data)


@router.get("/api/workspace/files")
async def api_workspace_files():
    files, total = await asyncio.to_thread(list_workspace_files)
    return {"files": files, "total": total}


@router.post("/api/workspace/upload")
async def api_workspace_upload(file: UploadFile = File(...)):
    name = Path(file.filename or "uploaded.txt").name
    data = await _read_upload(file)
    with errors_as({ValueError: 400, PermissionError: 400}):
        try:
            saved = await asyncio.to_thread(save_upload, name, data)
        except PermissionError:
            raise
        except OSError as exc:
            raise HTTPException(status_code=500, detail=f"Couldn't save the file: {exc.strerror or exc}")
    return {"path": saved, "size": len(data)}


@router.get("/api/workspace/files/{file_path:path}")
async def api_workspace_download(file_path: str):
    target = _workspace_file_or_404(file_path)
    return FileResponse(target, filename=target.name)


@router.delete("/api/workspace/files/{file_path:path}")
async def api_workspace_delete(file_path: str):
    target = _workspace_file_or_404(file_path)
    try:
        token = await trash.delete_file(target, lambda: safe_workspace_path(file_path))
    except OSError as exc:
        raise HTTPException(status_code=500, detail=f"Couldn't delete: {exc}")
    return {"deleted": True, "undo": token}
