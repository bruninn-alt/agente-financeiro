class NotFoundError(Exception):
    """Registro não existe (ou pertence a outro usuário)."""


class BusinessRuleError(Exception):
    """Regra de negócio violada (vira HTTP 422)."""


class InvalidMonthError(BusinessRuleError, ValueError):
    """Mês fora do formato AAAA-MM. Também é ValueError para validadores Pydantic."""


class AIError(Exception):
    """Mensagem pública acompanhada de diagnóstico sem dados do provedor."""

    def __init__(self, message: str, *, reason: str | None = None, provider_status: int | None = None):
        super().__init__(message)
        self.reason = reason
        self.provider_status = provider_status


class AIConfigurationError(AIError):
    """A integração de IA não está configurada corretamente."""


class AIProviderError(AIError):
    """Falha transitória ou resposta inválida do provedor de IA."""
