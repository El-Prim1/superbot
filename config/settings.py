import os
from dotenv import load_dotenv

load_dotenv()

BOT_TOKEN = os.getenv("BOT_TOKEN")
DATABASE_URL = os.getenv("DATABASE_URL")
SCHEDULER_TIMEZONE = os.getenv("SCHEDULER_TIMEZONE", "UTC")
WEEKLY_REMINDER_DAY = os.getenv("WEEKLY_REMINDER_DAY", "monday")
WEEKLY_REMINDER_HOUR = int(os.getenv("WEEKLY_REMINDER_HOUR", 10))
WEEKLY_REMINDER_MINUTE = int(os.getenv("WEEKLY_REMINDER_MINUTE", 0))
PORT = int(os.getenv("PORT", 8080))
