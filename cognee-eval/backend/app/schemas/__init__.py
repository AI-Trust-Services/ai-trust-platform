from pydantic import BaseModel


class EvaluateRequest(BaseModel):
    question: str


class EvidenceItem(BaseModel):
    text: str
    node_id: str
    score: float | None = None
