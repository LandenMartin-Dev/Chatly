import os

BASE_DIR = os.path.dirname(os.path.abspath(__file__))

DATABASE = os.path.join(BASE_DIR, "chat.db")
KEY_FILE = os.path.join(BASE_DIR, "secret.key")

SECRET_KEY = os.environ.get(
    "LITECHAT_SECRET",
    "changesecretkey" # change this secretkey
)

HOST = "0.0.0.0"
PORT = 8000

GLOBAL_RETENTION_DAYS = 7 # This's for global chat to reduce storage usage
MESSAGE_PAGE_SIZE = 20 # I forgot what is this


# This is owner account
ADMIN_USERNAME = os.environ.get("LITECHAT_ADMIN_USER", "admin")
ADMIN_PASSWORD = os.environ.get("LITECHAT_ADMIN_PASSWORD", "password ")
