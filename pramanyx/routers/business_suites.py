"""AI Factory's local business suites and reviewed threshold rules."""
from typing import Annotated

from fastapi import APIRouter, HTTPException, Path, Request

from pramanyx.evals import business_suites as suites
from pramanyx.evals import portfolio
from pramanyx.routers.training import require_training_allowed, reliability_access

router = APIRouter(prefix="/ai-factory/business-suites", tags=["ai-factory"])
Key = Annotated[str, Path(pattern="^[a-f0-9]{32}$")]


@router.get("")
def list_business_suites(request: Request):
    return suites.index(reliability_access(request))


@router.post("")
def create_business_suite(request: Request, body: suites.Create | portfolio.TaskCreate):
    reader = reliability_access(request)
    if isinstance(body, portfolio.TaskCreate):
        require_training_allowed()
        return portfolio.create(reader, body)
    return suites.create(reader, body)


@router.get("/{key}")
def read_business_suite(request: Request, key: Key):
    return suites.load(reliability_access(request), key).view()


@router.post("/{key}")
def review_business_suite(request: Request, key: Key, body: suites.Change | portfolio.TaskChange):
    suite = suites.load(reliability_access(request), key)
    if isinstance(suite, portfolio.Task) != isinstance(body, portfolio.TaskChange):
        raise HTTPException(409, "Wrong suite type.")
    if isinstance(body, portfolio.TaskChange) and body.command.action not in ("revoke", "retire"):
        require_training_allowed()
    return suite.change(body)
