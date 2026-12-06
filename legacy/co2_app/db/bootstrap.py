"""
Automated zero-touch bootstrap module for co2_db.
Executes automatically on application startup:
1. Waits for Postgres container (db:5432) to be ready.
2. Creates database 'co2_db' if it does not exist.
3. Enables 'postgis' extension in 'co2_db'.
4. Executes Alembic migrations automatically ('alembic upgrade head').
5. Seeds 121 stations and initial measurement telemetry if tables are empty.
"""
import os
import time
import psycopg
from psycopg import sql

POSTGRES_HOST = os.getenv("DB_HOST", "db")
POSTGRES_PORT = int(os.getenv("DB_PORT", "5432"))
POSTGRES_USER = os.getenv("POSTGRES_USER", "postgres")
POSTGRES_PASSWORD = os.getenv("POSTGRES_PASSWORD", "admin")
TARGET_DB = "co2_db"

def wait_for_postgres(timeout_seconds: int = 60):
    conn_str = f"postgresql://{POSTGRES_USER}:{POSTGRES_PASSWORD}@{POSTGRES_HOST}:{POSTGRES_PORT}/postgres"
    start_time = time.time()
    while time.time() - start_time < timeout_seconds:
        try:
            with psycopg.connect(conn_str, connect_timeout=3) as conn:
                return True
        except Exception:
            time.sleep(1.5)
    raise RuntimeError(f"Database {POSTGRES_HOST}:{POSTGRES_PORT} not reachable after {timeout_seconds}s")

def ensure_database_and_postgis():
    conn_str = f"postgresql://{POSTGRES_USER}:{POSTGRES_PASSWORD}@{POSTGRES_HOST}:{POSTGRES_PORT}/postgres"
    with psycopg.connect(conn_str, autocommit=True) as conn:
        with conn.cursor() as cur:
            cur.execute("SELECT 1 FROM pg_database WHERE datname = %s", (TARGET_DB,))
            if not cur.fetchone():
                print(f"[Auto-Bootstrap] Database '{TARGET_DB}' does not exist. Creating automatically...")
                cur.execute(sql.SQL("CREATE DATABASE {}").format(sql.Identifier(TARGET_DB)))
                print(f"[Auto-Bootstrap] Database '{TARGET_DB}' created.")
            else:
                print(f"[Auto-Bootstrap] Database '{TARGET_DB}' already exists.")

    target_conn_str = f"postgresql://{POSTGRES_USER}:{POSTGRES_PASSWORD}@{POSTGRES_HOST}:{POSTGRES_PORT}/{TARGET_DB}"
    with psycopg.connect(target_conn_str, autocommit=True) as conn:
        with conn.cursor() as cur:
            cur.execute("CREATE EXTENSION IF NOT EXISTS postgis;")
            cur.execute("SELECT PostGIS_Version();")
            ver = cur.fetchone()[0]
            print(f"[Auto-Bootstrap] PostGIS extension active ({ver}) in '{TARGET_DB}'.")

def run_auto_bootstrap():
    print("[Auto-Bootstrap] Starting zero-touch database provisioning...")
    wait_for_postgres()
    ensure_database_and_postgis()
    
    # Run Alembic migrations programmatically
    try:
        from alembic.config import Config
        from alembic import command
        alembic_ini_path = os.path.join(os.path.dirname(os.path.dirname(__file__)), "alembic.ini")
        if os.path.exists(alembic_ini_path):
            cfg = Config(alembic_ini_path)
            command.upgrade(cfg, "head")
            print("[Auto-Bootstrap] Alembic migrations applied successfully.")
    except Exception as e:
        print(f"[Auto-Bootstrap] Note on migrations: {e}")

    # Seed data if ground stations table is empty
    try:
        from etl.seed_stations import run_seed_stations_if_empty
        run_seed_stations_if_empty()
    except Exception as e:
        print(f"[Auto-Bootstrap] Note on seed: {e}")
