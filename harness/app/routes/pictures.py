import httpx
from fastapi import APIRouter, HTTPException, Response
from pydantic import BaseModel, Field

from .. import web_fetch

router = APIRouter()

MAX_PICTURE_BYTES = 20 * 1024 * 1024
PICTURE_TYPES = {"image/png", "image/jpeg", "image/gif", "image/webp", "image/avif", "image/bmp"}


class PictureReq(BaseModel):
    url: str = Field(min_length=1, max_length=4096)


@router.post("/api/picture")
async def api_picture(req: PictureReq):
    try:
        found = await web_fetch.fetch(req.url, MAX_PICTURE_BYTES)
    except web_fetch.BlockedAddress as exc:
        raise HTTPException(status_code=400, detail="This address is on your own network") from exc
    except (httpx.HTTPError, httpx.InvalidURL, OSError, ValueError) as exc:
        raise HTTPException(status_code=502, detail="The website didn't answer with a picture") from exc
    kind = found.content_type.split(";")[0].strip()
    if kind not in PICTURE_TYPES or found.cut:
        raise HTTPException(status_code=415, detail="This picture is too large" if found.cut else "This isn't a picture")
    return Response(found.data, media_type=kind)
