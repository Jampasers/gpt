"""api/security.py — API key auth dependency."""
from fastapi import Header, HTTPException, status

from config import config


async def require_api_key(x_api_key: str | None = Header(default=None, alias="X-API-Key")):
    """
    Kalau config.API_KEY kosong → API terbuka (dev mode).
    Kalau diisi → wajib match header X-API-Key.
    """
    if not config.API_KEY:
        return
    if x_api_key != config.API_KEY:
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Invalid or missing X-API-Key",
        )