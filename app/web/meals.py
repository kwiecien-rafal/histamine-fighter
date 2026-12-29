"""The public meal pages: the curated browse, and one meal in full."""

from urllib.parse import urlencode
from uuid import UUID

from fastapi import APIRouter, Depends, HTTPException, Query, Request, status
from fastapi.responses import HTMLResponse

from app.dependencies import get_meal_service
from app.enums import MealType
from app.services.meal_service import MealService, public_card, public_detail
from app.web.deps import templates

router = APIRouter()

# One screen of browse cards; the pager walks the approved pool in these steps.
BROWSE_PAGE_SIZE = 24


@router.get("/meals", response_class=HTMLResponse, name="web.meals")
async def browse_meals(
    request: Request,
    meal_type: MealType | None = Query(default=None, description="Filter to one meal type."),
    offset: int = Query(default=0, ge=0, description="How many meals to skip."),
    service: MealService = Depends(get_meal_service),
) -> HTMLResponse:
    """One page of the approved pool, filterable by meal type and paged by links."""
    rows, total = await service.list_approved(
        meal_type=meal_type, limit=BROWSE_PAGE_SIZE, offset=offset
    )
    next_offset = offset + BROWSE_PAGE_SIZE
    return templates.TemplateResponse(
        request,
        "meals.html",
        {
            "meals": [public_card(row) for row in rows],
            "total": total,
            "meal_type": meal_type,
            "meal_types": list(MealType),
            "browse_url": _browse_url,
            "first_shown": offset + 1,
            "last_shown": offset + len(rows),
            "previous_url": _browse_url(meal_type, max(offset - BROWSE_PAGE_SIZE, 0))
            if offset
            else None,
            "next_url": _browse_url(meal_type, next_offset) if next_offset < total else None,
        },
    )


@router.get("/meals/{meal_id}", response_class=HTMLResponse, name="web.meal_detail")
async def meal_detail(
    request: Request,
    meal_id: UUID,
    service: MealService = Depends(get_meal_service),
) -> HTMLResponse:
    """One approved meal in full. A pending, rejected, or unknown id all read as missing."""
    row = await service.get_approved(meal_id)
    if row is None:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND, detail="That meal is not in the public pool."
        )
    return templates.TemplateResponse(request, "meal_detail.html", {"meal": public_detail(row)})


def _browse_url(meal_type: MealType | None, offset: int) -> str:
    """A browse link for one filter and page."""
    params: list[tuple[str, str]] = []
    if meal_type is not None:
        params.append(("meal_type", meal_type.value))
    if offset:
        params.append(("offset", str(offset)))
    return f"/meals?{urlencode(params)}" if params else "/meals"
