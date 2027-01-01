from motor.motor_asyncio import AsyncIOMotorClient
from info import DATABASE_URI, DATABASE_NAME, MONGO_MAX_POOL_SIZE, MONGO_MIN_POOL_SIZE

# Single shared async MongoDB client & database handle for all DB modules.
client = AsyncIOMotorClient(
    DATABASE_URI,
    maxPoolSize=MONGO_MAX_POOL_SIZE,
    minPoolSize=MONGO_MIN_POOL_SIZE,
    serverSelectionTimeoutMS=10000,
)
db = client[DATABASE_NAME]
