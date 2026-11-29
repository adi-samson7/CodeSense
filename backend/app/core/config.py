"""Application configuration loaded from environment variables (prefix ``CODESENSE_``)."""
from __future__ import annotations

from functools import lru_cache
from pathlib import Path
from typing import Literal

from pydantic import Field
from pydantic_settings import BaseSettings, SettingsConfigDict

PROJECT_ROOT = Path(__file__).resolve().parents[3]


class Settings(BaseSettings):
    model_config = SettingsConfigDict(
        env_prefix="CODESENSE_",
        env_file=(str(PROJECT_ROOT / ".env"), ".env"),
        extra="ignore",
    )

    app_name: str = "CodeSense"
    environment: Literal["development", "production", "test"] = "development"
    log_level: str = "INFO"
    cors_origins: list[str] = Field(
        default_factory=lambda: ["http://localhost:5173", "http://127.0.0.1:5173"]
    )

    # Storage
    data_dir: Path = PROJECT_ROOT / "data"
    database_url: str | None = None  # defaults to sqlite file inside data_dir/application

    # Graph store
    graph_backend: Literal["embedded", "neo4j"] = "embedded"
    neo4j_uri: str = "bolt://localhost:7687"
    neo4j_user: str = "neo4j"
    neo4j_password: str = "codesense-password"

    # Vector store: leave url empty for embedded local mode
    qdrant_url: str | None = None
    qdrant_api_key: str | None = None

    # AI defaults (overridable from Settings UI; persisted in SQLite)
    ollama_url: str = "http://localhost:11434"
    chat_model: str = "qwen2.5:3b"
    embedding_model: str = "BAAI/bge-small-en-v1.5"
    reranker_model: str = "BAAI/bge-reranker-base"
    reranker_enabled: bool = True
    llm_timeout_seconds: float = 1800.0  # max wait between response chunks (slow CPU / thinking models)

    # Indexing
    max_file_size_kb: int = 512
    max_zip_size_mb: int = 200
    max_zip_entries: int = 50_000
    embedding_batch_size: int = 32
    chunk_max_lines: int = 120
    index_workers: int = 2
    allowed_local_roots: list[str] = Field(default_factory=list)  # empty = any readable dir

    # Retrieval
    retrieval_top_k: int = 8
    retrieval_candidates: int = 30
    graph_query_limit: int = 500
    retrieval_timeout_seconds: float = 30.0

    @property
    def repositories_dir(self) -> Path:
        return self.data_dir / "repositories"

    @property
    def embeddings_dir(self) -> Path:
        return self.data_dir / "embeddings"

    @property
    def graphs_dir(self) -> Path:
        return self.data_dir / "graphs"

    @property
    def application_dir(self) -> Path:
        return self.data_dir / "application"

    @property
    def resolved_database_url(self) -> str:
        if self.database_url:
            return self.database_url
        return f"sqlite:///{(self.application_dir / 'codesense.db').as_posix()}"

    def ensure_dirs(self) -> None:
        for d in (self.repositories_dir, self.embeddings_dir, self.graphs_dir, self.application_dir):
            d.mkdir(parents=True, exist_ok=True)


@lru_cache
def get_settings() -> Settings:
    s = Settings()
    s.ensure_dirs()
    return s
