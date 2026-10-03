from __future__ import annotations

import re
from datetime import date

from fastapi import Response

from ..schemas import CODE_RE
from ..services.common import Invalid

XLSX = "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet"


def xlsx_response(content: bytes, filename: str) -> Response:
    safe = re.sub(r"[^A-Za-z0-9_.-]+", "_", filename)
    return Response(content, media_type=XLSX, headers={"Content-Disposition": f'attachment; filename="{safe}"'})


def today() -> date:
    return date.today()


def check_code(value: str, label: str) -> str:
    value = re.sub(r"\s+", " ", value or "").strip()
    if not value:
        raise Invalid(f"{label} is missing")
    if len(value) > 60:
        raise Invalid(f"{label} '{value}' is too long")
    if not CODE_RE.match(value):
        raise Invalid(f"{label} '{value}' has characters that aren't allowed")
    return value


def import_result(*, dry_run: bool, total: int, errors: list[dict], **counts) -> dict:
    return {
        "dry_run": dry_run,
        "total_rows": total,
        "error_count": len(errors),
        "errors": errors[:200],
        **counts,
    }
