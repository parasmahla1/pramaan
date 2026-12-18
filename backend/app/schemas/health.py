from typing import Literal

from pydantic import BaseModel


class ApplicationInfo(BaseModel):
    app_name: str
    version: str
    environment: str
    status: Literal["ok"]


class HealthResponse(BaseModel):
    status: Literal["ok"]
    app_name: str
    version: str


class DatabaseHealthResponse(BaseModel):
    status: Literal["ok"]
    database: Literal["connected"]
