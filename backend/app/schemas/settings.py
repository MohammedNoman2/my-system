from datetime import datetime
from decimal import Decimal
from typing import Optional
from pydantic import BaseModel, EmailStr, field_validator, model_validator


class SettingsBase(BaseModel):
    office_name: str
    tagline: str  # Mandatory field
    address: str
    phone_numbers: str
    email: Optional[EmailStr] = None
    website: Optional[str] = None
    logo_image_url: Optional[str] = None
    logo_data: Optional[str] = None
    default_currency: str = "YER"
    footer_text: str


class SettingsUpdate(BaseModel):
    office_name: Optional[str] = None
    tagline: Optional[str] = None
    address: Optional[str] = None
    phone_numbers: Optional[str] = None
    email: Optional[EmailStr] = None
    website: Optional[str] = None
    logo_image_url: Optional[str] = None
    logo_data: Optional[str] = None
    default_currency: Optional[str] = None
    footer_text: Optional[str] = None


class PublicSettingsResponse(BaseModel):
    office_name: str
    tagline: str
    address: str
    phone_numbers: str
    email: Optional[str] = None
    website: Optional[str] = None
    logo_image_url: Optional[str] = None
    logo_data: Optional[str] = None
    default_currency: str = "YER"
    footer_text: str

    class Config:
        from_attributes = True


class SettingsResponse(SettingsBase):
    id: int
    created_at: datetime
    updated_at: datetime

    class Config:
        from_attributes = True


class ExchangeRateBase(BaseModel):
    from_currency: str
    to_currency: str
    rate: Decimal

    @field_validator("rate")
    @classmethod
    def validate_rate_positive(cls, v: Decimal) -> Decimal:
        if v is None or v <= Decimal("0"):
            raise ValueError("سعر الصرف يجب أن يكون أكبر من صفر")
        return v

    @model_validator(mode="after")
    def validate_distinct_currencies(self) -> "ExchangeRateBase":
        if (self.from_currency or "").strip().upper() == (self.to_currency or "").strip().upper():
            raise ValueError("لا يمكن تحديد سعر صرف لعملة مع نفسها")
        return self


class ExchangeRateCreate(ExchangeRateBase):
    pass


class ExchangeRateUpdate(BaseModel):
    rate: Decimal

    @field_validator("rate")
    @classmethod
    def validate_rate_positive(cls, v: Decimal) -> Decimal:
        if v is None or v <= Decimal("0"):
            raise ValueError("سعر الصرف يجب أن يكون أكبر من صفر")
        return v


class ExchangeRateResponse(ExchangeRateBase):
    id: int
    updated_at: datetime
    updated_by: Optional[int] = None

    class Config:
        from_attributes = True
