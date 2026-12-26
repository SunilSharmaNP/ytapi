"""YouTube metadata and format information endpoints."""

from fastapi import APIRouter, Depends

from app.config import Settings, get_settings
from app.schemas.common import SuccessResponse
from app.schemas.youtube import (
    VideoMetadata,
    YouTubeFormatsData,
    YouTubeFormatsRequest,
    YouTubeInfoRequest,
)
from app.security import AuthContext, require_api_key
from app.services.metadata import MetadataService

router = APIRouter(prefix="/api/v1/youtube", tags=["YouTube Metadata"])


@router.post("/info", response_model=SuccessResponse[VideoMetadata])
async def youtube_info(
    payload: YouTubeInfoRequest,
    _auth: AuthContext = Depends(require_api_key),
    settings: Settings = Depends(get_settings),
) -> SuccessResponse[VideoMetadata]:
    """Retrieve official metadata for a public YouTube video, Short, or playlist URL."""
    service = MetadataService(settings)
    metadata = await service.get_youtube_info(payload.url)
    return SuccessResponse(data=metadata)


@router.post("/formats", response_model=SuccessResponse[YouTubeFormatsData])
async def youtube_formats(
    payload: YouTubeFormatsRequest,
    _auth: AuthContext = Depends(require_api_key),
    settings: Settings = Depends(get_settings),
) -> SuccessResponse[YouTubeFormatsData]:
    """Return video metadata and legitimately available processing format options."""
    service = MetadataService(settings)
    data = await service.get_youtube_formats(
        payload.url,
        authorization_confirmed=payload.authorization_confirmed,
    )
    return SuccessResponse(data=data)
