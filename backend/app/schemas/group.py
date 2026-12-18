"""Pydantic schemas for Group CRUD operations."""

from datetime import datetime
from typing import Annotated

from pydantic import AfterValidator, BaseModel, Field, StringConstraints

from backend.app.schemas.not_null import IgnoresNullForRequiredColumns

FilamentType = Annotated[str, StringConstraints(strip_whitespace=True, to_upper=True, min_length=1, max_length=64)]
FilamentTypeAllowlist = Annotated[
    list[FilamentType], Field(max_length=128), AfterValidator(lambda items: list(dict.fromkeys(items)))
]
MATERIAL_POLICY_DESCRIPTION = (
    "Allowed material types for PrintOps-managed print starts with a known job account. "
    "Null disables the rule, an empty list authorizes no material. "
    "VP proxy connections and already running prints are outside its scope."
)


class GroupBrief(BaseModel):
    """Brief group info for embedding in other responses."""

    id: int
    name: str

    class Config:
        from_attributes = True


class GroupCreate(BaseModel):
    """Schema for creating a new group."""

    name: str
    description: str | None = None
    permissions: list[str] = []
    filament_type_allowlist: FilamentTypeAllowlist | None = Field(default=None, description=MATERIAL_POLICY_DESCRIPTION)


class GroupUpdate(IgnoresNullForRequiredColumns):
    """Schema for updating a group."""

    __orm_table__ = "groups"

    name: str | None = None
    description: str | None = None
    permissions: list[str] | None = None
    filament_type_allowlist: FilamentTypeAllowlist | None = Field(default=None, description=MATERIAL_POLICY_DESCRIPTION)


class GroupResponse(BaseModel):
    """Schema for group response."""

    id: int
    name: str
    description: str | None
    permissions: list[str]
    filament_type_allowlist: FilamentTypeAllowlist | None = Field(default=None, description=MATERIAL_POLICY_DESCRIPTION)
    is_system: bool
    user_count: int = 0
    created_at: datetime
    updated_at: datetime

    class Config:
        from_attributes = True


class GroupDetailResponse(GroupResponse):
    """Schema for detailed group response including users."""

    users: list["UserBrief"] = []


class UserBrief(BaseModel):
    """Brief user info for embedding in group response."""

    id: int
    username: str
    is_active: bool

    class Config:
        from_attributes = True


class PermissionInfo(BaseModel):
    """Schema for permission information."""

    value: str
    label: str


class PermissionCategory(BaseModel):
    """Schema for a category of permissions."""

    name: str
    permissions: list[PermissionInfo]


class PermissionsListResponse(BaseModel):
    """Schema for listing all permissions by category."""

    categories: list[PermissionCategory]
    all_permissions: list[str]


# Update forward references
GroupDetailResponse.model_rebuild()
