"""
File: health.py
Project: tracker-api
Created: Sunday, 12th July 2026
Author: Rene Engels

Copyright (c) 2025 Factory. All rights reserved.
"""

from pydantic import BaseModel


class HealthResponse(BaseModel):
    """
    Health response model.
    """

    status: str
    database: str
