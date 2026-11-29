import os

from strands.models import BedrockModel
from strands.models.anthropic import AnthropicModel
from strands.models.model import Model
from strands.models.openai import OpenAIModel

# Order is the order shown in the sidebar; the first one is the default.
# Empty string means "use the provider's own default" (Bedrock: Strands' default model).
DEFAULT_MODELS = {
    "Anthropic": "claude-sonnet-5-5",
    "OpenAI": "gpt-4o",
    "Bedrock": "",
}

# Providers that need an API key, and the environment variable their SDK reads it from.
# Bedrock uses the server's AWS credentials (AWS_PROFILE locally, an IAM role when deployed).
API_KEY_ENV = {"Anthropic": "ANTHROPIC_API_KEY", "OpenAI": "OPENAI_API_KEY"}
NEEDS_API_KEY = set(API_KEY_ENV)


def has_env_key(provider: str) -> bool:
    return bool(os.environ.get(API_KEY_ENV.get(provider, "")))


def build_model(provider: str, api_key: str = "", model_id: str = "") -> Model:
    model_id = model_id.strip() or DEFAULT_MODELS[provider]
    # Without a typed key, leave api_key unset so the SDK falls back to its environment variable.
    client_args = {"api_key": api_key} if api_key else {}
    if provider == "Anthropic":
        return AnthropicModel(client_args=client_args, model_id=model_id, max_tokens=4096)
    if provider == "OpenAI":
        return OpenAIModel(client_args=client_args, model_id=model_id)
    return BedrockModel(model_id=model_id) if model_id else BedrockModel()
