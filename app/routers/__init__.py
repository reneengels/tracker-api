"""
File: __init__.py
Project: tracker-api
Created: Sunday, 12th July 2026
Author: Rene Engels

Copyright (c) 2025 Factory. All rights reserved.
"""

from .admin import router as admin_router
from .auth import router as auth_router
from .health import router as health_router
from .task import router as task_router
from .ws import router as ws_router

__all__ = [
    "admin_router",
    "auth_router",
    "health_router",
    "task_router",
    "ws_router",
]
