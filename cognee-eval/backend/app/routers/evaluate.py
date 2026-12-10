from fastapi import APIRouter
from pydantic import BaseModel

from app import cognee_client
from app.schemas import EvaluateRequest, EvidenceItem

router = APIRouter(prefix="/evaluate", tags=["evaluate"])


class EvaluateResponse(BaseModel):
    answer: str
    source_evidence: list[EvidenceItem]
    knowledge_gap: bool


@router.post("", response_model=EvaluateResponse, status_code=201)
async def create_evaluation(body: EvaluateRequest) -> EvaluateResponse:
    """Run grounded Q&A: recall relevant passages, generate an answer, return."""
    passages = await cognee_client.recall(body.question)
    knowledge_gap = len(passages) == 0
    answer = await cognee_client.answer_question(body.question, passages)
    return EvaluateResponse(
        answer=answer,
        source_evidence=[
            EvidenceItem(text=p["text"], node_id=p["node_id"], score=p.get("score"))
            for p in passages[:5]
        ],
        knowledge_gap=knowledge_gap,
    )
