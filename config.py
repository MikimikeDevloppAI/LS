"""
Configuration pour l'extraction des données Spezialitätenliste (SL)
"""
from pathlib import Path

# Chemins
BASE_DIR = Path(__file__).parent
DATA_DIR = BASE_DIR / "data"
ZIP_DIR = DATA_DIR / "zip"
XLS_DIR = DATA_DIR / "xls"

# Créer les répertoires si nécessaire
ZIP_DIR.mkdir(parents=True, exist_ok=True)
XLS_DIR.mkdir(parents=True, exist_ok=True)

# Base de données PostgreSQL (Supabase local)
DB_CONFIG = {
    "host": "localhost",
    "port": 54322,
    "database": "postgres",
    "user": "postgres",
    "password": "postgres"
}

DB_URL = f"postgresql://{DB_CONFIG['user']}:{DB_CONFIG['password']}@{DB_CONFIG['host']}:{DB_CONFIG['port']}/{DB_CONFIG['database']}"

# URLs des fichiers ZIP
BASE_URL = "https://www.spezialitaetenliste.ch"
YEARS = range(2018, 2026)  # 2018 à 2025 inclus

ZIP_URLS = {
    year: f"{BASE_URL}/BAG_xls_{year}.zip"
    for year in YEARS
}

# Noms des sheets à extraire pour les indications
INDICATION_SHEETS = {
    "fr": ["Indications MP", "Indications"],
    "de": ["PM Indikationen", "Indikationen"]
}
