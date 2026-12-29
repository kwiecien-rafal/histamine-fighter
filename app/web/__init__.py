"""Server-rendered HTML pages: the app's whole public surface.

Routes here are thin: they call the service layer through ``Depends`` providers, hand
the resulting view models to a template, and hold no business logic. They are kept out
of the OpenAPI schema.
"""

from fastapi import APIRouter

from app.web import admin, lookup, meals, pages

router = APIRouter(include_in_schema=False)
router.include_router(pages.router)
router.include_router(meals.router)
router.include_router(lookup.router)
router.include_router(admin.router)
