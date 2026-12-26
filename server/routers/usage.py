"""Studio owner controls. Project and connection-test history are disjoint."""

from fastapi import APIRouter, Depends, HTTPException
from sqlmodel import Session

from ..db import get_session
from ..services import dispatch_policy as dispatch

router = APIRouter(prefix="/settings/usage", tags=["settings"])


@router.get("/{scope}")
def usage(scope: str, session: Session = Depends(get_session)) -> dict:
    return dispatch.dashboard(session, scope)


@router.put("/{scope}")
def configure(scope: str, body: dispatch.Policy) -> dispatch.Policy:
    for grant in body.grants:
        if scope == dispatch.STUDIO and grant.operation == "translation" and grant.manuscript:
            raise HTTPException(422, "Only source translations belong to the library.")
        if grant.operation not in ("vision", "translation") and (scope == dispatch.STUDIO) != (grant.operation in ("test", "playground")):
            raise HTTPException(422, "Choose the correct project or studio scope.")
    return dispatch.save(scope, body)
