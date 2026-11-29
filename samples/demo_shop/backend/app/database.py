import os

from sqlalchemy import create_engine
from sqlalchemy.orm import declarative_base, sessionmaker

DATABASE_URL = os.getenv("DATABASE_URL", "sqlite:///shop.db")
Base = declarative_base()
SessionLocal = sessionmaker(bind=create_engine(DATABASE_URL))


def get_session():
    return SessionLocal()
