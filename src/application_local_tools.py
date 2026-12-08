"""Install the application's trusted local-tool lifecycle policies."""

from functools import lru_cache


@lru_cache(maxsize=1)
def configure_local_tool_products():
    from src.local_tools.product_policy import register_product_policies
    from src.wecom_conversation.operations import product_agent_policy

    register_product_policies(product_agent_policy())
