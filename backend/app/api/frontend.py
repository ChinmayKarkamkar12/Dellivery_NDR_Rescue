"""Serves the built frontend (frontend/dist) from the API, so one service is the whole site.

Files in the build are served as they are; any other page path gets index.html, and the
frontend's router takes over. Unknown API paths still get a JSON 404.
"""

from pathlib import Path

from fastapi import FastAPI, HTTPException
from fastapi.responses import FileResponse

# Vite puts a content hash in every file name under assets/, so they never change.
IMMUTABLE = "public, max-age=31536000, immutable"
REVALIDATE = "no-cache"
API_PREFIXES = ("api/", "openapi.json")


def mount_frontend(app: FastAPI, root: Path) -> None:
    """Call after every API router is included: the catch-all must come last."""
    root = root.resolve()
    index = root / "index.html"
    if not index.is_file():
        raise RuntimeError(f"FRONTEND_DIR has no index.html: {root}")

    @app.get("/{path:path}", include_in_schema=False)
    async def frontend(path: str) -> FileResponse:
        if path.startswith(API_PREFIXES) or path == "api":
            raise HTTPException(status_code=404, detail="Not Found")
        if path:
            candidate = (root / path).resolve()
            # resolve() follows "..", so this keeps every request inside the build.
            if candidate.is_relative_to(root) and candidate.is_file():
                cache = IMMUTABLE if path.startswith("assets/") else REVALIDATE
                return FileResponse(candidate, headers={"Cache-Control": cache})
            if path.startswith("assets/"):
                raise HTTPException(status_code=404, detail="Not Found")
        return FileResponse(index, headers={"Cache-Control": REVALIDATE})
