"""Serving the content of the files that runs hold."""

from collections.abc import Iterable
from http import HTTPStatus
from urllib.parse import quote

from fastapi import APIRouter, HTTPException, Response

from evaltrack.core.files import INLINE_IMAGE_TYPES, is_sha256, sniff_media_type
from evaltrack.repositories import RunRepository

# A file never changes under its hash.
_CACHE_FOREVER = "private, max-age=31536000, immutable"


def build_files_router(repositories: Iterable[RunRepository]) -> APIRouter:
    """A file is named by its hash alone, so the route asks each repository in
    turn. Two runs from different repositories can then be compared without
    the page knowing which one holds a file."""
    mounted = list(repositories)
    router = APIRouter(prefix="/api/files")

    @router.get("/{sha256}")
    def get_file(sha256: str, *, name: str | None = None) -> Response:  # pyright: ignore[reportUnusedFunction]
        """The content of one file. `name` is the name to download it under."""
        if not is_sha256(sha256):
            raise HTTPException(HTTPStatus.BAD_REQUEST, "not a SHA-256")
        content = next(
            (
                found
                for repository in mounted
                if (found := repository.load_file(sha256)) is not None
            ),
            None,
        )
        if content is None:
            raise HTTPException(HTTPStatus.NOT_FOUND, f"file not found: {sha256}")
        # The type is the one the content shows, never one a run claims. A
        # file served from this origin as a page could act as the dashboard,
        # so only an image is shown, and everything else is a download.
        media_type = sniff_media_type(content)
        headers = {"Cache-Control": _CACHE_FOREVER}
        if media_type not in INLINE_IMAGE_TYPES:
            media_type = "application/octet-stream"
            filename = quote(name or sha256, safe="")
            headers["Content-Disposition"] = f"attachment; filename*=UTF-8''{filename}"
        return Response(content=content, media_type=media_type, headers=headers)

    return router
