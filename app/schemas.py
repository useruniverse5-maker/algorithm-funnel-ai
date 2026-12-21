from typing import Literal
from pydantic import BaseModel, Field


class SupportDecision(BaseModel):
    reply_text: str = Field(
        description="Concise, persuasive, natural message adapted to the active channel (max 3 short sentences for chat, or crisp bullet points for Ads reports)."
    )
    intent: Literal[
        "sales_inquiry",
        "booking",
        "ecommerce_order",
        "ads_analysis",
        "support",
        "general",
        "human_handoff",
    ] = Field(description="Classified primary intent of the user message.")
    escalate_to_human: bool = Field(
        description="True ONLY when escalation rules require human specialist intervention."
    )
    confidence_score: float = Field(
        ge=0.0, le=1.0, description="Confidence level in the grounded response."
    )


class WidgetChatRequest(BaseModel):
    tenant_id: str
    visitor_id: str
    visitor_name: str = "Visitante Web"
    text: str
    utm_source: str = ""
    utm_medium: str = ""
    utm_campaign: str = ""
    gclid: str = ""