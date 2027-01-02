
from mongodb_client import users_collection

users_collection.create_index(
    "email",
    unique=True
)

print("Unique student email index created successfully!")
