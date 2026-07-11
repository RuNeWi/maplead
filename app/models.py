from __future__ import annotations

from enum import Enum
from typing import Optional

from pydantic import BaseModel, Field


class BusinessCategory(str, Enum):
    ALL = "all"
    BEAUTY = "beauty"
    RESTAURANT = "restaurant"
    MEDICAL = "medical"
    AUTO = "auto"
    FITNESS = "fitness"
    RETAIL = "retail"
    SERVICES = "services"
    HOTEL = "hotel"
    EDUCATION = "education"


CATEGORY_QUERIES: dict[BusinessCategory, list[str]] = {
    BusinessCategory.ALL: [
        "салон красоты",
        "стоматология",
        "кафе",
        "ресторан",
        "автосервис",
        "фитнес клуб",
        "магазин одежды",
        "юридические услуги",
        "гостиница",
        "клиника",
        "барбершоп",
        "цветочный магазин",
        "автомойка",
        "ветеринарная клиника",
        "строительная компания",
    ],
    BusinessCategory.BEAUTY: ["салон красоты", "барбершоп", "маникюр", "спа салон"],
    BusinessCategory.RESTAURANT: ["кафе", "ресторан", "пиццерия", "суши бар", "столовая"],
    BusinessCategory.MEDICAL: ["стоматология", "клиника", "медицинский центр", "аптека"],
    BusinessCategory.AUTO: ["автосервис", "автомойка", "шиномонтаж", "автосалон"],
    BusinessCategory.FITNESS: ["фитнес клуб", "йога студия", "бассейн", "спортзал"],
    BusinessCategory.RETAIL: ["магазин одежды", "цветочный магазин", "мебельный магазин"],
    BusinessCategory.SERVICES: ["юридические услуги", "бухгалтерские услуги", "ремонт техники"],
    BusinessCategory.HOTEL: ["гостиница", "отель", "хостел"],
    BusinessCategory.EDUCATION: ["языковая школа", "детский центр", "автошкола"],
}

# Категории, которым чаще всего нужен сайт
WEBSITE_NEED_CATEGORIES = {
    "салон", "красот", "барбер", "маникюр", "спа",
    "стоматолог", "клиник", "медицин", "аптек",
    "кафе", "ресторан", "пицц", "суши", "бар", "столов",
    "автосервис", "автомойк", "шиномонтаж",
    "фитнес", "йога", "спорт", "бассейн",
    "магазин", "бутик", "мебель", "цвет",
    "юрид", "бухгалтер", "нотариус",
    "гостиниц", "отель", "хостел",
    "школ", "образован", "курс",
    "строитель", "ремонт", "дизайн",
    "ветеринар", "зоо",
}


class ScrapeRequest(BaseModel):
    city: str = Field(..., min_length=2, description="Город для поиска")
    category: BusinessCategory = BusinessCategory.ALL
    custom_query: Optional[str] = Field(None, description="Свой поисковый запрос")
    max_results: int = Field(50, ge=5, le=200)
    min_reviews: int = Field(0, ge=0, le=1000)
    min_rating: float = Field(0.0, ge=0.0, le=5.0)
    require_phone: bool = False
    only_without_website: bool = True
    only_needs_website: bool = True


class CompanyPhoto(BaseModel):
    url: str
    preview_url: Optional[str] = None


class Company(BaseModel):
    id: str
    name: str
    address: str
    city: str
    phone: Optional[str] = None
    phones: list[str] = []
    website: Optional[str] = None
    social_links: list[str] = []
    categories: list[str] = []
    rating: Optional[float] = None
    reviews_count: int = 0
    working_hours: Optional[str] = None
    description: Optional[str] = None
    photos: list[CompanyPhoto] = []
    main_photo: Optional[str] = None
    latitude: Optional[float] = None
    longitude: Optional[float] = None
    yandex_url: str
    needs_website_score: int = Field(0, description="0-100, насколько вероятно нужен сайт")
    has_social_only: bool = False
    query_source: str = ""


class ScrapeProgress(BaseModel):
    status: str
    message: str
    current: int = 0
    total: int = 0
    companies_found: int = 0
    companies: list[Company] = []


class ScrapeResult(BaseModel):
    success: bool
    message: str
    total_found: int
    companies: list[Company]
    city: str
    filters_applied: dict
