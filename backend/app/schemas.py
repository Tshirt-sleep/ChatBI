from typing import Literal
from uuid import UUID

from pydantic import BaseModel, ConfigDict, EmailStr, Field


class RegisterRequest(BaseModel):
    email: EmailStr
    password: str = Field(min_length=10, max_length=128)
    invitation_code: str | None = Field(default=None, max_length=128)


class LoginRequest(BaseModel):
    email: EmailStr
    password: str = Field(min_length=1, max_length=128)


class AuthResponse(BaseModel):
    authenticated: bool = True
    email: str | None = None
    mode: str
    csrf_token: str
    message: str


class SheetSelection(BaseModel):
    sheet_name: str = Field(min_length=1, max_length=255)


class DatasetRename(BaseModel):
    name: str = Field(min_length=1, max_length=100)


class CurrentDatasetUpdate(BaseModel):
    dataset_id: UUID


class DatasetFieldSettings(BaseModel):
    data_type: Literal["text", "integer", "number", "money", "date", "datetime", "boolean"]
    date_format: str = Field(default="auto", max_length=40)
    decimal_separator: Literal[".", ","] = "."
    thousands_separator: Literal[".", ",", "", " "] = ","


class DatasetMappingsUpdate(BaseModel):
    mappings: dict[str, UUID | None]
    field_settings: dict[UUID, DatasetFieldSettings] = Field(default_factory=dict)
    aliases: dict[str, list[str]] = Field(default_factory=dict)


class DatasetDeleteRequest(BaseModel):
    mode: Literal["keep_history", "delete_history"]


class ManagedPostgresConnectionRequest(BaseModel):
    model_config = ConfigDict(populate_by_name=True)
    name: str = Field(default="我的 PostgreSQL 数据源", min_length=1, max_length=120)
    host: str = Field(min_length=1, max_length=255)
    port: int = Field(default=5432, ge=5432, le=5432)
    database: str = Field(min_length=1, max_length=128)
    username: str = Field(min_length=1, max_length=128)
    password: str = Field(min_length=1, max_length=512)
    schema_name: str = Field(alias="schema", min_length=1, max_length=63)


class ManagedPostgresSemanticRequest(BaseModel):
    relation: str = Field(min_length=1, max_length=63)
    grain: Literal["order", "item"]
    business_view_semantics_confirmed: bool = False
    order_id_column: str = Field(min_length=1, max_length=63)
    metric_columns: dict[str, str] = Field(default_factory=dict, max_length=4)
    dimension_columns: dict[str, str] = Field(default_factory=dict, max_length=5)
    confirm_metric_ids: list[str] = Field(default_factory=list, max_length=6)
    confirm_dimension_ids: list[str] = Field(default_factory=list, max_length=5)


class ManagedPostgresEnableRequest(BaseModel):
    readonly_permissions_verified: Literal[True]
    query_results_verified: Literal[True]
    source_isolation_verified: Literal[True]


class SemanticOverrideRequest(BaseModel):
    config: dict = Field(max_length=4)
