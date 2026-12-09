"""LangSmith 追踪开关：未配置不启用，配置后投影成 LangChain 约定的环境变量。"""

from __future__ import annotations

import os

import pytest
from app.core import observability
from app.core.config import Settings


@pytest.fixture(autouse=True)
def clean_env():
    observability.clear_langsmith_env()
    yield
    observability.clear_langsmith_env()


def _settings(**kwargs) -> Settings:
    return Settings(_env_file=None, **kwargs)


def test_disabled_by_default():
    assert observability.apply_langsmith_env(_settings(langsmith_enabled=False)) is False
    assert observability.tracing_enabled() is False


def test_missing_key_is_not_enabled():
    settings = _settings(langsmith_enabled=True, langsmith_api_key="")
    assert observability.apply_langsmith_env(settings) is False
    assert observability.tracing_enabled() is False


def test_enabled_projects_env():
    settings = _settings(
        langsmith_enabled=True,
        langsmith_api_key="ls-key",
        langsmith_project="proj",
        langsmith_endpoint="https://example.test",
    )
    assert observability.apply_langsmith_env(settings) is True
    assert observability.tracing_enabled() is True
    assert os.environ["LANGCHAIN_API_KEY"] == "ls-key"
    assert os.environ["LANGCHAIN_PROJECT"] == "proj"
    assert os.environ["LANGCHAIN_ENDPOINT"] == "https://example.test"


def test_clear_removes_env():
    observability.apply_langsmith_env(
        _settings(langsmith_enabled=True, langsmith_api_key="ls-key")
    )
    observability.clear_langsmith_env()
    assert observability.tracing_enabled() is False
    assert "LANGCHAIN_API_KEY" not in os.environ
