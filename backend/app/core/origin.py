import os
from urllib.parse import urlsplit


def allowed_origins() -> list[str]:
    configured = os.getenv("PUBLIC_ORIGINS", "")
    origins = [item.strip().rstrip("/") for item in configured.split(",") if item.strip()]
    if not origins and os.getenv("OKIARI_ENV") == "development":
        return ["http://localhost:5173", "http://127.0.0.1:5173"]
    return origins


def validate_origins() -> None:
    production = os.getenv("OKIARI_ENV", "production") != "development"
    origins = allowed_origins()
    if not origins:
        raise RuntimeError("PUBLIC_ORIGINS must contain an explicit application origin")
    for origin in origins:
        url = urlsplit(origin)
        schemes = {"https"} if production else {"https", "http"}
        if (url.scheme not in schemes or not url.hostname or url.username is not None or url.path
                or url.query or url.fragment or "*" in origin):
            raise RuntimeError("Invalid application origin")


def origin_allowed(origin: str | None) -> bool:
    return origin is not None and origin in allowed_origins()
