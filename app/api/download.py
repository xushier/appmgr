"""带 Range 支持的文件响应（下载与公开分享共用）。"""

from __future__ import annotations

from pathlib import Path
from urllib.parse import quote

from fastapi import HTTPException, status
from fastapi.responses import StreamingResponse

from ..services import storage

CHUNK = 512 * 1024


def _quote(value: str) -> str:
    return quote(value, safe="")


def range_response(path: Path, filename: str, range_header: str | None):
    size = path.stat().st_size
    start, end = 0, size - 1
    partial = False
    if range_header and range_header.startswith("bytes="):
        spec = range_header[len("bytes=") :].split(",")[0].strip()
        first, _, last = spec.partition("-")
        try:
            if first:
                start = max(int(first), 0)
                end = int(last) if last else size - 1
            else:
                start = max(size - int(last), 0)
        except ValueError:
            start, end = 0, size - 1
        if size == 0 or start > end or start >= size:
            raise HTTPException(status.HTTP_416_REQUESTED_RANGE_NOT_SATISFIABLE, detail="Range 不合法")
        end = min(end, size - 1)
        partial = True

    length = end - start + 1

    def iterator():
        with storage.open_read(path) as fh:
            fh.seek(start)
            remaining = length
            while remaining > 0:
                chunk = fh.read(min(CHUNK, remaining))
                if not chunk:
                    break
                remaining -= len(chunk)
                yield chunk

    headers = {
        "Accept-Ranges": "bytes",
        "Content-Length": str(length),
        "Content-Disposition": f"attachment; filename*=UTF-8''{_quote(filename)}",
    }
    if partial:
        headers["Content-Range"] = f"bytes {start}-{end}/{size}"
    return StreamingResponse(
        iterator(), status_code=206 if partial else 200, headers=headers, media_type="application/octet-stream"
    )