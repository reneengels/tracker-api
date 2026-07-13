"""
File: mcp_main.py
Project: tracker-api
Created: Sunday, 12th July 2026
Author: Rene Engels

Copyright (c) 2025 Factory. All rights reserved.
"""

if __name__ == "__main__":
    import uvicorn

    from app.config import settings
    from app.mcp.server import build_app

    uvicorn.run(
        build_app(),
        host=settings.HOST,
        port=settings.MCP_PORT,
    )
