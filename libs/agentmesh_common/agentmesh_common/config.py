"""Environment-driven configuration. No cloud-provider specific code lives here."""
import os


def env(name: str, default: str | None = None) -> str:
    value = os.environ.get(name, default)
    if value is None:
        raise RuntimeError(f"Required environment variable {name} is not set")
    return value


def env_int(name: str, default: int) -> int:
    return int(os.environ.get(name, str(default)))


def env_float(name: str, default: float) -> float:
    return float(os.environ.get(name, str(default)))


def env_bool(name: str, default: bool) -> bool:
    return os.environ.get(name, str(default)).strip().lower() in ("1", "true", "yes", "on")


class Settings:
    """Settings shared by every service. Each service reads what it needs."""

    def __init__(self, service_name: str):
        self.service_name = service_name
        self.api_token = env("AGENTMESH_API_TOKEN", "dev-local-token")
        if env_bool("AGENTMESH_REQUIRE_SECRETS", False) and self.api_token == "dev-local-token":
            raise RuntimeError("AGENTMESH_API_TOKEN must be set to a real secret when AGENTMESH_REQUIRE_SECRETS=true")
        self.analysis_url = env("ANALYSIS_BASE_URL", "http://localhost:8001")
        self.order_url = env("ORDER_BASE_URL", "http://localhost:8081")
        self.inventory_url = env("INVENTORY_BASE_URL", "http://localhost:8082")
        self.payment_url = env("PAYMENT_BASE_URL", "http://localhost:8083")
        self.worker_url = env("WORKER_BASE_URL", "http://localhost:8084")
        self.control_url = env("CONTROL_BASE_URL", "http://localhost:8002")
        self.rabbitmq_url = env("RABBITMQ_URL", "amqp://guest:guest@localhost:5672/%2F")
        self.http_connect_timeout = env_float("HTTP_CONNECT_TIMEOUT_SECONDS", 2.0)
        self.http_read_timeout = env_float("HTTP_READ_TIMEOUT_SECONDS", 5.0)
        self.report_spans = env_bool("REPORT_SPANS", True)
        self.otlp_endpoint = os.environ.get("OTEL_EXPORTER_OTLP_ENDPOINT", "")
        self.log_level = env("LOG_LEVEL", "INFO")
