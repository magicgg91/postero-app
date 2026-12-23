"""Routes : serveur MCP (/mcp, voir mcp.py) et son jeton (Réglages › Accès Claude)."""
import json

from fastapi import APIRouter, Request
from fastapi.responses import JSONResponse, Response
from pydantic import BaseModel

from .. import journal, mcp

router = APIRouter()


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


@router.get("/api/mcp")
def mcp_status():
    return mcp.status()


class TokenIn(BaseModel):
    write: bool = True


@router.post("/api/mcp/token")
def mcp_create(body: TokenIn):
    """Nouveau jeton, rendu cette fois seulement ; l'ancien cesse de marcher."""
    token = mcp.create(body.write)
    journal.log("settings", "mcp", {"state": "token", "write": body.write})
    return {"token": token, **mcp.status()}


@router.put("/api/mcp")
def mcp_write(body: TokenIn):
    mcp.set_write(body.write)
    journal.log("settings", "mcp", {"state": "write", "write": body.write})
    return mcp.status()


@router.delete("/api/mcp/token")
def mcp_revoke():
    mcp.revoke()
    journal.log("settings", "mcp", {"state": "revoked"})
    return mcp.status()
