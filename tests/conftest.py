import pytest_asyncio
from mongomock_motor import AsyncMongoMockClient
from beanie import init_beanie
from model import Nsesa_model

@pytest_asyncio.fixture(autouse=True)
async def init_test_db():
    client = AsyncMongoMockClient()
    db = client["test_nsesa"]
    await init_beanie(database=db, document_models=Nsesa_model)
    yield db
    client.close()
