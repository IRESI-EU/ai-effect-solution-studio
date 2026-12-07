from pydantic_settings import BaseSettings


class Settings(BaseSettings):
    database_url: str = "postgresql+psycopg://solution_studio:solution_studio@postgres:5432/solution_studio"
    orchestrator_base_url: str = "http://host.docker.internal:18000"
    orchestrator_api_key: str = ""
    session_cookie_name: str = "ai_effect_session"
    # Personal access tokens for the run API (see docs/RUN_API.md).
    access_tokens_enabled: bool = True
    access_tokens_max_per_user: int = 10
    access_tokens_max_days: int = 365
    # Bundles (docs/BUNDLES.md): the orchestrator a downloaded bundle runs. The published image
    # (.github/workflows/bundle-images.yml) wins; set it empty to build from the source below.
    bundle_orchestrator_image: str = (
        "ghcr.io/iresi-eu/aie-orchestrator:b12cf2fce9b2"
        "@sha256:52f2fabd0290a053f4474b0aa188a7bea18ee199141a6eff5bea900cb34ab6f3"
    )
    bundle_orchestrator_git: str = "https://github.com/AI-EFFECT/ai-effect-wp3.git"
    bundle_orchestrator_ref: str = "b12cf2fce9b21f0d97d039514fc9d5a4a92681c3"
    bundle_orchestrator_context: str = "orchestrator"
    session_hours: int = 12
    # Set on a copy of the platform (e.g. staging) whose accounts are synced from the
    # main platform: the main platform's address. Sign-up and password changes are
    # then refused here and people are pointed to it.
    accounts_managed_by: str = ""
    secure_cookies: bool = False
    bootstrap_admin_email: str = ""
    bootstrap_admin_password: str = ""
    bootstrap_admin_name: str = "Platform Administrator"
    service_contract_path: str = "/service-contracts"
    # Saved run outputs (see services/run_snapshots.py)
    run_snapshot_max_bytes: int = 1_048_576  # larger outputs are saved trimmed
    run_snapshot_retention_days: int = 90  # 0 keeps saved outputs forever
    # Design with AI (see app/design_ai). Provider "openai" works with any
    # OpenAI-compatible endpoint (OpenAI, Azure-compatible gateways, or a local
    # small model served by Ollama/vLLM via design_ai_base_url).
    design_ai_enabled: bool = False
    design_ai_provider: str = "offline"  # "openai" or "offline"
    design_ai_base_url: str = "https://api.openai.com/v1"
    design_ai_api_key: str = ""
    design_ai_model: str = "gpt-4.1-mini"
    design_ai_timeout_seconds: int = 60
    design_ai_daily_requests_per_user: int = 40
    # Total AI requests each person may make (0 = no total limit). When used up,
    # people can ask for more and an administrator approves extra requests.
    design_ai_total_requests_per_user: int = 0
    design_ai_default_top_up: int = 100


settings = Settings()
