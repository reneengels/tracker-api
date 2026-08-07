"""
File: dependecies.py
Project: tracker-api
Created: Sunday, 12th July 2026
Author: Rene Engels

Copyright (c) 2025 Factory. All rights reserved.
"""

from typing import Any

from fastapi import Request


def get_dependency(request: Request) -> Any:
    """
    Get dependency.

    Args:
        request: FastAPI Request object (injected by dependency system).

    Returns:
        Any: The dependency.
    """
    # return request.app.state.dependency
    return None
