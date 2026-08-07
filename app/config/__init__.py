"""
File: __init__.py
Project: tracker-api
Created: Sunday, 12th July 2026
Author: Rene Engels

Copyright (c) 2025 Factory. All rights reserved.
"""

from .settings import SettingsDep, get_settings, settings

__all__ = ["settings", "get_settings", "SettingsDep"]
