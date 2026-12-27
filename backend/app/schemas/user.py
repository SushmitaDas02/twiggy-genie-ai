from enum import Enum
from typing import Annotated, Self

from pydantic import BaseModel, ConfigDict, EmailStr, Field, field_validator, model_validator


class Diet(str, Enum):
    VEG = "veg"
    NONVEG = "nonveg"
    JAIN = "jain"
    EGGETARIAN = "eggetarian"


def normalize_allergens(value: list[str]) -> list[str]:
    normalized = []
    for allergen in value:
        clean = allergen.strip().casefold()
        if not clean:
            raise ValueError("Allergen names cannot be empty")
        if clean not in normalized:
            normalized.append(clean)
    return normalized


class UserSignup(BaseModel):
    name: Annotated[str, Field(min_length=1, max_length=120)]
    email: EmailStr
    password: Annotated[str, Field(min_length=8, max_length=128)]
    address: Annotated[str, Field(min_length=1, max_length=500)]
    city: Annotated[str, Field(min_length=1, max_length=100)]
    diet: Diet
    allergens: list[Annotated[str, Field(min_length=1, max_length=64)]] = Field(
        default_factory=list,
        max_length=50,
    )
    budget: Annotated[float, Field(gt=0, le=1_000_000)]
    lat: Annotated[float, Field(ge=-90, le=90)] | None = None
    lng: Annotated[float, Field(ge=-180, le=180)] | None = None

    @field_validator("name", "address", "city")
    @classmethod
    def strip_required_text(cls, value: str) -> str:
        clean = value.strip()
        if not clean:
            raise ValueError("Value cannot be empty")
        return clean

    @field_validator("email")
    @classmethod
    def normalize_email(cls, value: EmailStr) -> str:
        return str(value).strip().casefold()

    @field_validator("allergens")
    @classmethod
    def clean_allergens(cls, value: list[str]) -> list[str]:
        return normalize_allergens(value)

    @model_validator(mode="after")
    def validate_coordinates(self) -> Self:
        if (self.lat is None) != (self.lng is None):
            raise ValueError("Both latitude and longitude must be provided together")
        return self


class UserLogin(BaseModel):
    email: EmailStr
    password: Annotated[str, Field(min_length=1, max_length=128)]

    @field_validator("email")
    @classmethod
    def normalize_email(cls, value: EmailStr) -> str:
        return str(value).strip().casefold()


class UserUpdate(BaseModel):
    name: Annotated[str, Field(min_length=1, max_length=120)] | None = None
    email: EmailStr | None = None
    address: Annotated[str, Field(min_length=1, max_length=500)] | None = None
    city: Annotated[str, Field(min_length=1, max_length=100)] | None = None
    diet: Diet | None = None
    allergens: list[Annotated[str, Field(min_length=1, max_length=64)]] | None = Field(
        default=None,
        max_length=50,
    )
    budget: Annotated[float, Field(gt=0, le=1_000_000)] | None = None
    lat: Annotated[float, Field(ge=-90, le=90)] | None = None
    lng: Annotated[float, Field(ge=-180, le=180)] | None = None

    @field_validator("name", "address", "city")
    @classmethod
    def strip_optional_text(cls, value: str | None) -> str | None:
        if value is None:
            return value
        clean = value.strip()
        if not clean:
            raise ValueError("Value cannot be empty")
        return clean

    @field_validator("email")
    @classmethod
    def normalize_email(cls, value: EmailStr | None) -> str | None:
        return str(value).strip().casefold() if value is not None else None

    @field_validator("allergens")
    @classmethod
    def clean_allergens(cls, value: list[str] | None) -> list[str] | None:
        return normalize_allergens(value) if value is not None else None

    @model_validator(mode="after")
    def reject_null_updates(self) -> Self:
        if any(getattr(self, field) is None for field in self.model_fields_set):
            raise ValueError("Profile fields cannot be set to null")
        if not self.model_fields_set:
            raise ValueError("At least one profile field must be provided")
        if ("lat" in self.model_fields_set) != ("lng" in self.model_fields_set):
            raise ValueError("Both latitude and longitude must be provided together")
        return self


class EvaluationTokenRequest(BaseModel):
    diet: Diet = Diet.VEG
    allergens: list[Annotated[str, Field(min_length=1, max_length=64)]] = Field(
        default_factory=list,
        max_length=50,
    )
    city: Annotated[str, Field(min_length=1, max_length=100)] | None = "Bengaluru"
    budget: Annotated[int, Field(gt=0, le=1_000_000)] | None = 2000
    lat: Annotated[float, Field(ge=-90, le=90)] | None = None
    lng: Annotated[float, Field(ge=-180, le=180)] | None = None

    @field_validator("allergens")
    @classmethod
    def clean_allergens(cls, value: list[str]) -> list[str]:
        return normalize_allergens(value)

    @field_validator("city")
    @classmethod
    def strip_city(cls, value: str | None) -> str | None:
        if value is None:
            return value
        clean = value.strip()
        if not clean:
            raise ValueError("City cannot be empty")
        return clean

    @model_validator(mode="after")
    def validate_coordinates(self) -> Self:
        if (self.lat is None) != (self.lng is None):
            raise ValueError("Both latitude and longitude must be provided together")
        return self


class UserRead(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: str
    name: str
    email: str
    address: str
    city: str
    lat: float | None = None
    lng: float | None = None
    diet: Diet
    allergens: list[str]
    default_budget: float
    is_active: bool


class AuthResponse(BaseModel):
    access_token: str
    token_type: str = "bearer"
    user: UserRead


class EvaluationTokenResponse(BaseModel):
    token: str
