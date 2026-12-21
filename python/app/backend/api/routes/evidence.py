"""Route: /api/evidence — the sentences of a cited item that carry a claim.

Asked on a click on `[Quelle N]`: the browser names the item the citation
points at and the sentence of the answer around the number; the answer is
verbatim sentences of that item for the viewer to paint (`services.evidence`).
A read like the search: whoever may open the report (a reader of its project,
`deps.item_readable_or_404`) may see which of its sentences a claim rests on.
"""
from __future__ import annotations

from fastapi import APIRouter, HTTPException, Request
from pydantic import BaseModel, Field

from backend.data import connect
from backend.services import evidence

router = APIRouter()

#: The claim is one sentence of an answer; anything longer is not a claim.
MAX_CLAIM_CHARS = 2000


class EvidenceRequest(BaseModel):
    item_type: str = Field(min_length=1, max_length=200)
    item_id: int
    claim: str = Field(max_length=MAX_CLAIM_CHARS)


@router.post("/api/evidence")
def api_evidence(req: EvidenceRequest, request: Request) -> dict:
    from backend.api.deps import item_readable_or_404

    conn = connect()
    try:
        # The sentences of a file put into a chat are its person's.
        item_readable_or_404(conn, req.item_type, req.item_id, request)
        exists = conn.execute(
            "SELECT 1 FROM item_text WHERE item_type = ? AND item_id = ? LIMIT 1",
            (req.item_type, req.item_id)).fetchone()
        if exists is None:
            raise HTTPException(404, f"no text for {req.item_type} {req.item_id}")
        # The cross-encoder or embedder it asks counts as the evidence
        # ranking of the asker's group (`backend.data.usage`).
        from backend.data.usage import record
        with record.spending(record.EVIDENCE):
            return evidence.locate(conn, req.item_type, req.item_id, req.claim)
    finally:
        conn.close()
