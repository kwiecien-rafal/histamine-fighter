"""The landing page, the Learn articles, the two legal pages, and robots.txt."""

from fastapi import APIRouter, Request
from fastapi.responses import HTMLResponse, PlainTextResponse

from app.web.deps import templates

router = APIRouter()

ROBOTS_TXT = "User-agent: *\nAllow: /\nDisallow: /admin\n"


@router.get("/", response_class=HTMLResponse, name="web.home")
async def home(request: Request) -> HTMLResponse:
    """The landing page: the pitch and the two ways in."""
    return templates.TemplateResponse(request, "home.html", {})


@router.get("/learn", response_class=HTMLResponse, name="web.learn")
async def learn(request: Request) -> HTMLResponse:
    """The static articles about histamine."""
    return templates.TemplateResponse(request, "learn.html", {})


@router.get("/privacy", response_class=HTMLResponse, name="web.privacy")
async def privacy(request: Request) -> HTMLResponse:
    """The privacy policy."""
    return templates.TemplateResponse(request, "privacy.html", {})


@router.get("/terms", response_class=HTMLResponse, name="web.terms")
async def terms(request: Request) -> HTMLResponse:
    """The terms of service."""
    return templates.TemplateResponse(request, "terms.html", {})


@router.get("/robots.txt", response_class=PlainTextResponse)
async def robots() -> PlainTextResponse:
    """Crawler rules, served from the root because that is the only place crawlers look."""
    return PlainTextResponse(ROBOTS_TXT)
