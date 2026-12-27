"""Routes : serveur MCP (/mcp, voir mcp.py) et son jeton (Réglages › Accès Claude)."""
import json

from fastapi import APIRouter, Depends, HTTPException, Request
from fastapi.responses import JSONResponse, Response
from pydantic import BaseModel

from .. import auth, journal, mcp
from ..deps import client_ip, require_admin
from ..i18n import tr

router = APIRouter()
# Réglages › Accès Claude : réservé à l'administrateur (audit SEC-19 du 27 décembre 2026)
ADMIN = [Depends(require_admin)]


def _rpc(request: Request, body: bytes):
    entry = getattr(request.state, "mcp", None)
    if not entry:  # le middleware a déjà vérifié le jeton ; défense en profondeur
        return JSONResponse({"error": "jeton requis"}, status_code=401)
    try:
        msg = json.loads(body or b"null")
    except ValueError:
        return JSONResponse(mcp._rpc_error(None, -32700, "JSON invalide"), status_code=400)
    if isinstance(msg, list):  # lots : retirés du protocole (2025-06-18)
        return JSONResponse(mcp._rpc_error(None, -32600, "Lots non pris en charge"), status_code=400)
    out = mcp.handle(msg, entry)
    if out is None:
        return Response(status_code=202)
    return JSONResponse(out, headers={"MCP-Protocol-Version": mcp.PROTOCOLS[0]})


@router.post("/mcp")
async def rpc(request: Request):
    from starlette.concurrency import run_in_threadpool
    return await run_in_threadpool(_rpc, request, await request.body())


@router.post("/mcp/{token}")
async def rpc_path(request: Request, token: str):
    from starlette.concurrency import run_in_threadpool
    return await run_in_threadpool(_rpc, request, await request.body())


@router.api_route("/mcp", methods=["GET", "DELETE"])
@router.api_route("/mcp/{token}", methods=["GET", "DELETE"])
def no_stream(token: str = ""):
    """Pas de flux SSE ni de session à fermer : serveur sans état, réponses JSON."""
    return Response(status_code=405, headers={"Allow": "POST"})


def _need_password() -> bool:
    return auth.local_enabled() and auth.account() is not None


@router.get("/api/mcp", dependencies=ADMIN)
def mcp_status():
    return {**mcp.status(), "need_password": _need_password()}


class TokenIn(BaseModel):
    write: bool = True
    password: str = ""


@router.post("/api/mcp/token", dependencies=ADMIN)
def mcp_create(request: Request, body: TokenIn):
    """Nouveau jeton, rendu cette fois seulement ; l'ancien cesse de marcher. Le mot de passe du compte local est
    redemandé (choix de Guillaume du 27 décembre 2026, audit SEC-29), freiné comme la connexion."""
    if _need_password():
        ip = client_ip(request)
        wait = auth.password_wait(ip, True)
        if wait:
            raise HTTPException(429, tr("Trop d'essais : réessayez dans {wait} s", wait=wait))
        if not auth.password_ok(ip, auth.account()["user"], body.password):
            journal.safe("account", "password_failed", {"ip": ip, "for": "mcp"})
            raise HTTPException(403, tr("Mot de passe incorrect"))
    token = mcp.create(body.write)
    journal.log("settings", "mcp", {"state": "token", "write": body.write})
    return {"token": token, **mcp.status(), "need_password": _need_password()}


@router.put("/api/mcp", dependencies=ADMIN)
def mcp_write(body: TokenIn):
    mcp.set_write(body.write)
    journal.log("settings", "mcp", {"state": "write", "write": body.write})
    return {**mcp.status(), "need_password": _need_password()}


@router.delete("/api/mcp/token", dependencies=ADMIN)
def mcp_revoke():
    mcp.revoke()
    journal.log("settings", "mcp", {"state": "revoked"})
    return {**mcp.status(), "need_password": _need_password()}
