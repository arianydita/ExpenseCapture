"""One-time setup and manual reset of the demo data.

Usage (from the project root, with .env values exported):
    python scripts/seed.py
"""
import os
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from api.lib.db import service  # noqa: E402
from api.lib.demo_seed import DEMO_USERS, demo_email, reset_demo  # noqa: E402

if __name__ == "__main__":
    for var in ("SUPABASE_URL", "SUPABASE_SERVICE_ROLE_KEY", "DEMO_PASSWORD"):
        if not os.environ.get(var):
            sys.exit(f"Missing environment variable {var}")
    reset_demo(service())
    print("Demo data ready. Accounts:")
    for key, name, role, *_ in DEMO_USERS:
        print(f"  {role:16} {demo_email(key)}")
