from pydantic_settings import BaseSettings


class Settings(BaseSettings):
    openai_api_key: str

    db_host: str = "localhost"
    db_port: int = 5432
    db_name: str = "studentportal-catalogcourses-db"
    db_user: str = "postgres"
    db_password: str = "8289"

    chunk_size: int = 1200
    chunk_overlap: int = 200
    top_k: int = 5

    embedding_model: str = "text-embedding-3-small"
    generation_model: str = "gpt-4o-mini"

    class Config:
        env_file = ".env"


settings = Settings()