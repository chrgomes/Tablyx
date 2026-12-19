"""Reset the LOCAL development database to a fresh demo restaurant.

    python scripts/reset_demo.py --yes [--base http://localhost:8000]

Deletes every row in every application table (all tenants), then recreates the demo through the API with
seed_demo.py: owner@example.com / demo-password-123, staff PINs 1111 (manager), 2222 and 3333 (servers),
4444 (cashier), 0000 (owner), and the online store at /order/ember-king-st.

Refuses to run unless POS_ENVIRONMENT is "development" and the database is on this machine. The API server
must be running. Devices registered before the reset must be registered again.
"""
import argparse
import os
import subprocess
import sys
from pathlib import Path
from urllib.parse import urlsplit

import httpx
import psycopg

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from app.core.config import get_settings  # noqa: E402

LOCAL_HOSTS = {"localhost", "127.0.0.1", "::1"}
EMAIL, PASSWORD, SLUG = "owner@example.com", "demo-password-123", "ember-king-st"


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--yes", action="store_true", help="confirm: delete all data in the local database")
    ap.add_argument("--base", default="http://localhost:8000")
    args = ap.parse_args()

    settings = get_settings()
    url = settings.migration_database_url
    host = urlsplit(url.replace("postgresql+psycopg", "postgresql")).hostname
    if settings.environment != "development" or host not in LOCAL_HOSTS:
        sys.exit(f"Refusing: only for a local development database (environment={settings.environment}, host={host}).")
    if not args.yes:
        sys.exit("This deletes ALL data in the local database. Run again with --yes to confirm.")

    with psycopg.connect(url.replace("postgresql+psycopg", "postgresql")) as conn:
        tables = [r[0] for r in conn.execute(
            "SELECT tablename FROM pg_tables WHERE schemaname = 'public' AND tablename <> 'alembic_version'")]
        conn.execute("TRUNCATE " + ", ".join(f'"{t}"' for t in tables) + " RESTART IDENTITY CASCADE")
    print(f"Emptied {len(tables)} tables.")

    seed = Path(__file__).with_name("seed_demo.py")
    subprocess.run([sys.executable, str(seed), "--base", args.base, "--email", EMAIL, "--password", PASSWORD],
                   check=True, env=os.environ)

    c = httpx.Client(base_url=f"{args.base}/api/v1", timeout=30)
    tok = c.post("/auth/login", json={"email": EMAIL, "password": PASSWORD}).raise_for_status().json()
    h = {"Authorization": f"Bearer {tok['access_token']}"}
    loc = c.get("/locations", headers=h).raise_for_status().json()[0]["id"]
    sf = c.get(f"/locations/{loc}/storefront", headers=h).raise_for_status().json()
    for k in ("location_id", "public_url", "online_payments_ready", "email_configured", "sms_configured",
              "updated_at"):
        sf.pop(k, None)
    sf.update(slug=SLUG, enabled=True)
    c.put(f"/locations/{loc}/storefront", headers=h, json=sf).raise_for_status()
    print(f"Online store: /order/{SLUG}")


if __name__ == "__main__":
    main()
