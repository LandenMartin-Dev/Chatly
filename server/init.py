import json
import os

BASE_DIR = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
with open(os.path.join(BASE_DIR, "config.json"), encoding="utf-8") as file:
    settings: dict = json.load(file)

DATABASE = os.path.join(BASE_DIR, settings["DATABASE"])
KEY_FILE = os.path.join(BASE_DIR, settings["KEY_FILE"])
SECRET_KEY = os.environ.get(
    "LITECHAT_SECRET",
    settings["SECRET_KEY"]
)

network_settings: dict = settings["NETWORK"]
HOST = network_settings["HOST"]
PORT = int(network_settings["PORT"])

GLOBAL_RETENTION_DAYS = int(settings["GRD"])
MESSAGE_PAGE_SIZE = int(settings["MPS"])

# This is owner account
admin_settings: dict = settings["ADMIN"]
ADMIN_USERNAME = os.environ.get(
    "LITECHAT_ADMIN_USER", admin_settings["USERNAME"]
)
ADMIN_PASSWORD = os.environ.get(
    "LITECHAT_ADMIN_PASSWORD", admin_settings["PASSWORD"]
)
