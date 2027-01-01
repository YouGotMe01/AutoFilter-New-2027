from motor.motor_asyncio import AsyncIOMotorClient
from info import DATABASE_URI, DATABASE_NAME

# Single shared async MongoDB client & database handle for all DB modules.
client = AsyncIOMotorClient(
    DATABASE_URI,
    maxPoolSize=50,
    minPoolSize=5,
    serverSelectionTimeoutMS=10000,
)
db = client[DATABASE_NAME]
