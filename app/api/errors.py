from fastapi import FastAPI, Request, status
from fastapi.responses import JSONResponse

from app.services.errors import AIConfigurationError, AIError, AIProviderError, BusinessRuleError, NotFoundError


def _ai_error_body(exc: AIError) -> dict[str, str | int]:
    body: dict[str, str | int] = {"detail": str(exc)}
    if exc.reason is not None:
        body["code"] = exc.reason
    if exc.provider_status is not None:
        body["provider_status"] = exc.provider_status
    return body


def register_error_handlers(app: FastAPI) -> None:
    @app.exception_handler(NotFoundError)
    async def _not_found(_: Request, exc: NotFoundError):
        return JSONResponse({"detail": str(exc)}, status_code=status.HTTP_404_NOT_FOUND)

    @app.exception_handler(AIConfigurationError)
    async def _ai_config(_: Request, exc: AIConfigurationError):
        return JSONResponse(_ai_error_body(exc), status_code=status.HTTP_503_SERVICE_UNAVAILABLE)

    @app.exception_handler(AIProviderError)
    async def _ai_provider(_: Request, exc: AIProviderError):
        return JSONResponse(_ai_error_body(exc), status_code=status.HTTP_502_BAD_GATEWAY)

    @app.exception_handler(BusinessRuleError)
    async def _rule(_: Request, exc: BusinessRuleError):
        return JSONResponse({"detail": str(exc)}, status_code=422)
