"""Application hints emitted after committed Runner lifecycle transitions."""

from loguru import logger


def notify_runner_terminal(runner, connection_factory):
    if runner.get('source') != 'wecom_proxy':
        return
    try:
        from src.wecom_conversation.monitor_wake import publish_runner_terminal

        publish_runner_terminal(runner, connection_factory)
    except Exception as error:
        logger.warning('企微终态唤醒失败，继续定期派发 error={}', type(error).__name__)
