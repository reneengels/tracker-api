"""
File: __init__.py
Project: tracker-api
Created: Sunday, 12th July 2026
Author: Rene Engels

Copyright (c) 2025 Factory. All rights reserved.
"""

from .exceptions import (
    APIException,
    AgentGateForbiddenException,
    ForbiddenException,
    InvalidTransitionException,
    NotFoundException,
    OptimisticLockException,
    TaskAlreadyClaimedException,
    UnauthorizedException,
    ValidationException,
    api_exception_handler,
    general_exception_handler,
    validation_exception_handler,
)
from .logger import get_logger, setup_logging

__all__ = [
    "get_logger",
    "setup_logging",
    "APIException",
    "NotFoundException",
    "ValidationException",
    "UnauthorizedException",
    "ForbiddenException",
    "InvalidTransitionException",
    "OptimisticLockException",
    "TaskAlreadyClaimedException",
    "AgentGateForbiddenException",
    "api_exception_handler",
    "validation_exception_handler",
    "general_exception_handler",
]
