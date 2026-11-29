"""AI javobi sxemasi (TZ §6.4). Uchala provayder ham shu Pydantic modelni qaytaradi."""
from enum import Enum

from pydantic import BaseModel, Field


class Category(str, Enum):
    it = "it"
    design = "design"
    marketing = "marketing"
    sales = "sales"
    finance = "finance"
    legal = "legal"
    hr_admin = "hr_admin"
    education = "education"
    medicine = "medicine"
    construction = "construction"
    production = "production"
    logistics = "logistics"
    service = "service"
    other = "other"


class Level(str, Enum):
    intern = "intern"
    junior = "junior"
    middle = "middle"
    senior = "senior"
    lead = "lead"


class Currency(str, Enum):
    UZS = "UZS"
    USD = "USD"
    EUR = "EUR"
    RUB = "RUB"


class WorkFormat(str, Enum):
    office = "office"
    remote = "remote"
    hybrid = "hybrid"


class EmploymentType(str, Enum):
    full_time = "full_time"
    part_time = "part_time"
    project = "project"
    internship = "internship"
    shift = "shift"


class Vacancy(BaseModel):
    title: str = Field(description="Lavozim nomi")
    category: Category
    level: Level | None = None
    company: str | None = None
    salary_from: int | None = None
    salary_to: int | None = None
    salary_currency: Currency | None = None
    salary_negotiable: bool = False
    city: str | None = None
    address: str | None = Field(default=None, description="Ko'cha, tuman, bino")
    landmark: str | None = Field(default=None, description="Mo'ljal")
    work_format: WorkFormat | None = None
    employment_type: EmploymentType | None = None
    schedule: str | None = None
    experience: str | None = None
    requirements: list[str] = Field(default_factory=list)
    responsibilities: list[str] = Field(default_factory=list)
    conditions: list[str] = Field(default_factory=list)
    phones: list[str] = Field(default_factory=list)
    telegram_contacts: list[str] = Field(default_factory=list)
    emails: list[str] = Field(default_factory=list)
    apply_links: list[str] = Field(default_factory=list)
    deadline: str | None = None


class Extraction(BaseModel):
    is_vacancy: bool
    is_suspicious: bool
    suspicious_reason: str | None = None
    vacancies: list[Vacancy] = Field(default_factory=list, description="Ko'pi bilan 5 ta")
