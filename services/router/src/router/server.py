"""Local-only FastAPI service: the assistant (chat_api.py), and the
spec search that the EDI tools use for their citations.

Bound to 127.0.0.1 only (docs/threat-model.md S1) and gated by a
shared-secret token (docs/threat-model.md S2). Tools run in the agents' MCP
servers, never in this process.
"""

from collections.abc import AsyncIterator
from contextlib import asynccontextmanager

from fastapi import Depends, FastAPI, Header, HTTPException
from pydantic import BaseModel

from router import chat_api, tool_server
from router.auth import ensure_token, verify_token
from router.logging_utils import log_retrieval, message_fingerprint
from router.retrieval import retrieve


@asynccontextmanager
async def lifespan(_app: FastAPI) -> AsyncIterator[None]:
    yield
    await tool_server.close_all()


app = FastAPI(title="Local assistant", version="0.2.0", lifespan=lifespan)

_token = ensure_token()


def require_auth(authorization: str | None = Header(default=None)) -> None:
    presented = None
    if authorization and authorization.startswith("Bearer "):
        presented = authorization.removeprefix("Bearer ")
    if not verify_token(presented, _token):
        raise HTTPException(status_code=401, detail="invalid or missing token")


app.include_router(chat_api.api, dependencies=[Depends(require_auth)])


class RetrieveRequest(BaseModel):
    message: str
    domain: str
    k: int = 5
    doc_ids: list[str] | None = None  # only search these documents


class CitedChunkResponse(BaseModel):
    doc_id: str
    sha256: str
    section: str
    score: float
    text: str
    delimited_block: str


@app.get("/health")
def health() -> dict:
    return {"status": "ok"}


@app.post(
    "/retrieve",
    response_model=list[CitedChunkResponse],
    dependencies=[Depends(require_auth)],
)
def retrieve_chunks(body: RetrieveRequest) -> list[CitedChunkResponse]:
    try:
        chunks = retrieve(body.domain, body.message, k=body.k, doc_ids=body.doc_ids)
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc

    log_retrieval(
        {
            "message": message_fingerprint(body.message),
            "domain": body.domain,
            "result_count": len(chunks),
            "top_score": chunks[0].score if chunks else None,
        }
    )

    return [
        CitedChunkResponse(
            doc_id=c.doc_id,
            sha256=c.sha256,
            section=c.section,
            score=c.score,
            text=c.text,
            delimited_block=c.as_delimited_block(),
        )
        for c in chunks
    ]
