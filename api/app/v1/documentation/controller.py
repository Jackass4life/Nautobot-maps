"""The documentation (#433, #463; #624): the guides as pages and as JSON, their
images, the endpoint list, and the API page with its spec.

Two routers: ``router`` as the other sections', and ``spec_router`` for
/api/docs and /api/openapi.json (#592 review), behind the same sign-in rules
(``check_request``), as the current app serves them (#483): with
AUTH_REQUIRE_VIEWER they need the viewer role, and a rejected or status-only
token is refused.

The help pages (#824): ``help:read`` the Start and Use guides, ``help:admin`` the
rest, the API page, its spec and the endpoint list."""

from fastapi import APIRouter, Depends, FastAPI, HTTPException, Request
from fastapi.responses import JSONResponse, Response

from app.auth import permissions
from app.auth.dependencies import CurrentUserDep, check_request
from app.core.settings import settings
from app.frontend import controller as frontend
from app.frontend import files
from app.services import apidocs_service as apidocs
from app.services import auth_service
from app.services import guide_service as guide
from app.v1 import deps, sections
from app.v1.common import dtos as common
from app.v1.documentation import dtos

OPENAPI_URL = "/api/openapi.json"
DOCS_URL = "/api/docs"

router = APIRouter(
    route_class=deps.AppRoute,
    dependencies=deps.ROUTER_DEPENDENCIES,
    tags=sections.tag("documentation"),
)
spec_router = APIRouter(
    dependencies=[Depends(check_request)],
    include_in_schema=False,
    tags=sections.tag("documentation"),
)

P = permissions.Permission
# Either: which guides, the route itself checks (``_check_guide``).
ANY_HELP = deps.require_permission(P.HELP_READ, P.HELP_ADMIN)


def _check_guide(request: Request, user, slug: str) -> None:  # type: ignore[no-untyped-def]
    """Refused (403) a guide its group's permission doesn't open (#824)."""
    need = permissions.help_permission(guide.GROUP_BY_SLUG.get(slug))
    refused = auth_service.permission_problem(user, settings, (need,), request.method)
    if refused is not None:
        raise deps.ApiError(*refused)


def _readable(request: Request, user) -> list[dict]:  # type: ignore[no-untyped-def]
    """The guides this caller may open, in order."""
    may = {
        need
        for need in (P.HELP_READ, P.HELP_ADMIN)
        if auth_service.permission_problem(user, settings, (need,), request.method) is None
    }
    return [item for item in guide.contents() if permissions.help_permission(item["group"]) in may]


@router.get(
    "/help",
    dependencies=[ANY_HELP],
    name="help.help_page",
    include_in_schema=False,
)
@router.get(
    "/help/{slug}",
    dependencies=[ANY_HELP],
    name="help.help_page",
    include_in_schema=False,
)
def help_page(slug: str = "overview"):
    """The documentation: the overview, then each guide.

    Built with Nuxt (#463); the page reads ``/api/help/<slug>``.  An unknown
    guide is a 404 here, not a page that says so. A guide the caller's role may
    not read (#824) is the shell too: the page says so (the guide's text is the
    API's, which refuses it), as the web container answers.
    """
    if guide.page(slug) is None:
        raise HTTPException(status_code=404)
    return frontend.shell()


@router.get(
    "/api/v1/help/{slug}",
    dependencies=[ANY_HELP],
    name="help.api_help",
    response_model=dtos.HelpPage,
    responses={404: {"model": common.Error, "description": "No such guide"}},
)
def api_help(request: Request, user: CurrentUserDep, slug: str):
    """One documentation page (#433): its title and HTML, and the list of the guides
    the caller may open (#824)."""
    found = guide.page(slug)
    if found is None:
        if not guide.contents():
            # An API image built without the docs context (#672).
            return deps.Json({"error": guide.NOT_INCLUDED}, status_code=404)
        return deps.Json({"error": "No such guide"}, status_code=404)
    _check_guide(request, user, slug)
    return deps.Json({**found, "contents": _readable(request, user)})


@router.get(
    "/help/images/{name:path}",
    dependencies=[ANY_HELP],
    name="help.help_image",
    include_in_schema=False,
)
def help_image(request: Request, name: str):
    """The screenshots the documentation shows."""
    return files.send(request, guide.IMAGES, name, max_age=3600)


@router.get(
    "/api/v1/endpoints",
    dependencies=[deps.require_permission(P.HELP_ADMIN)],
    name="ops.api_endpoints",
    response_model=dtos.Endpoints,
)
def api_endpoints():
    """Every page and API endpoint as JSON: methods, parameters, body and role (#230)."""
    return deps.Json({"endpoints": apidocs.endpoints()})


@spec_router.get(OPENAPI_URL, dependencies=[deps.require_permission(P.HELP_ADMIN)])
def openapi(request: Request) -> JSONResponse:
    app: FastAPI = request.app
    return JSONResponse(app.openapi())


@spec_router.get(DOCS_URL, dependencies=[deps.require_permission(P.HELP_ADMIN)])
def docs() -> Response:
    """The API page: web's page with Swagger UI bundled (the current app's, #483), under
    the strict CSP. FastAPI's own loads scripts from a CDN, which the CSP blocks."""
    return frontend.shell()
