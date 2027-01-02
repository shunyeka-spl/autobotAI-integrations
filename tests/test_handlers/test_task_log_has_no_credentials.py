"""handle_task must not write a task's credentials to the log.

The ECS executor runs at LOG_LEVEL=DEBUG and returns its log to the caller of
"test action", so whatever is logged here leaves the platform.
"""
import logging
from unittest import mock

from autobotAI_integrations.handlers import task_handler


def test_credentials_are_not_logged_at_debug(sample_integration_dict, sample_python_task):
    task = sample_python_task(sample_integration_dict(cspName="git"))
    task.creds.envs = {"AWS_SECRET_ACCESS_KEY": "s3cr3t-canary"}
    lines = []

    class Collect(logging.Handler):
        def emit(self, record):
            lines.append(record.getMessage())

    handler, level = Collect(), task_handler.logger.level
    task_handler.logger.addHandler(handler)
    task_handler.logger.setLevel(logging.DEBUG)
    try:
        service = mock.Mock()
        service.python_sdk_processor.return_value = ([], [])
        with mock.patch.object(task_handler.integration_service_factory, "get_service", return_value=service):
            task_handler.handle_task(task)
    finally:
        task_handler.logger.removeHandler(handler)
        task_handler.logger.setLevel(level)

    assert any("Task type" in line for line in lines)
    assert not any("s3cr3t-canary" in line for line in lines)
