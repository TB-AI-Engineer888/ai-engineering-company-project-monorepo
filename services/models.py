from datetime import datetime, timezone
from typing import List, Optional

from sqlmodel import Field, Relationship, SQLModel


def _utc_now() -> datetime:
    return datetime.now(timezone.utc)


class MedicalSupply(SQLModel, table=True):
    __tablename__ = "medical_supplies"

    id: Optional[int] = Field(default=None, primary_key=True)
    name: str
    sku: str = Field(index=True, unique=True)
    category: str
    unit: str
    country: str

    deliveries: List["SupplyDelivery"] = Relationship(back_populates="supply")
    consumptions: List["SupplyConsumption"] = Relationship(back_populates="supply")


class SupplyDelivery(SQLModel, table=True):
    __tablename__ = "supply_deliveries"

    id: Optional[int] = Field(default=None, primary_key=True)
    supply_id: int = Field(foreign_key="medical_supplies.id")
    quantity: int
    vendor_name: str
    clinic_id: int
    created_at: datetime = Field(default_factory=_utc_now)
    user_uuid: str

    supply: Optional[MedicalSupply] = Relationship(back_populates="deliveries")


class SupplyConsumption(SQLModel, table=True):
    __tablename__ = "supply_consumptions"

    id: Optional[int] = Field(default=None, primary_key=True)
    supply_id: int = Field(foreign_key="medical_supplies.id")
    quantity: int
    consumption_type: str
    clinic_id: int
    created_at: datetime = Field(default_factory=_utc_now)
    user_uuid: str

    supply: Optional[MedicalSupply] = Relationship(back_populates="consumptions")


class RfpTicket(SQLModel, table=True):
    __tablename__ = "rfp_tickets"

    ticket_id: str = Field(primary_key=True)
    rfp_id: Optional[str] = Field(default=None, index=True)
    status: str = Field(index=True)
    raw_pdf_path: str
    original_filename: str
    error_message: Optional[str] = None
    handoff_ready: bool = Field(default=False)
    handoff_payload: Optional[str] = None
    created_at: datetime = Field(default_factory=_utc_now)
    updated_at: datetime = Field(default_factory=_utc_now)


class RfpMetadata(SQLModel, table=True):
    __tablename__ = "rfp_metadata"

    id: Optional[int] = Field(default=None, primary_key=True)
    ticket_id: str = Field(foreign_key="rfp_tickets.ticket_id", index=True)
    client_name: Optional[str] = None
    client_country: Optional[str] = None
    program_type: Optional[str] = None
    covered_population: Optional[str] = None
    deadline: Optional[str] = None
    budget_range: Optional[str] = None
    departments_needed: Optional[str] = None
    currency: Optional[str] = None
    flesch_kincaid_grade: Optional[float] = None
    flesch_reading_ease: Optional[float] = None
    gunning_fog: Optional[float] = None
    smog_index: Optional[float] = None
    coleman_liau_index: Optional[float] = None
    automated_readability_index: Optional[float] = None
    word_count: int = 0
    estimated_tokens: int = 0
    processing_cost_band: Optional[str] = None
    is_rfp: Optional[bool] = None
    classification_reason: Optional[str] = None
    contains_phi: bool = Field(default=False)


class DepartmentSection(SQLModel, table=True):
    __tablename__ = "department_sections"

    id: Optional[int] = Field(default=None, primary_key=True)
    ticket_id: str = Field(foreign_key="rfp_tickets.ticket_id", index=True)
    department_id: str = Field(index=True)
    key_aspects: str
    open_questions: Optional[str] = None
    contact_name: str
    contact_role: str
    draft_content: Optional[str] = None
    evaluation_results: Optional[str] = None
    approval_status: Optional[str] = None
    approver: Optional[str] = None
    approved_at: Optional[datetime] = None


class RfpFinalDocument(SQLModel, table=True):
    __tablename__ = "rfp_final_documents"

    id: Optional[int] = Field(default=None, primary_key=True)
    ticket_id: str = Field(foreign_key="rfp_tickets.ticket_id", index=True, unique=True)
    currency: Optional[str] = None
    body: str
    sections_json: str
    generated_at: datetime = Field(default_factory=_utc_now)


class RfpNodeTrace(SQLModel, table=True):
    __tablename__ = "rfp_node_traces"

    id: Optional[int] = Field(default=None, primary_key=True)
    ticket_id: str = Field(foreign_key="rfp_tickets.ticket_id", index=True)
    department_id: Optional[str] = Field(default=None, index=True)
    agent: str
    input_text: str
    output_text: str
    created_at: datetime = Field(default_factory=_utc_now)
