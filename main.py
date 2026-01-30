"""
Script principal pour l'extraction des données Spezialitätenliste (SL)

Usage:
    python main.py              # Exécute tout le pipeline
    python main.py download     # Télécharge uniquement les ZIP
    python main.py extract      # Extrait uniquement les XLS
    python main.py import       # Importe uniquement dans la DB
    python main.py init-db      # Initialise uniquement le schéma DB
"""
import sys

from download_sl import download_all_zips, main as download_main
from extract_xls import extract_all_years, main as extract_main
from import_db import init_database, import_all_files, main as import_main


def run_full_pipeline():
    """Exécute le pipeline complet: téléchargement, extraction, import."""
    print("=" * 60)
    print("PIPELINE COMPLET - Extraction Spezialitätenliste")
    print("=" * 60)

    # Étape 1: Téléchargement
    print("\n" + "=" * 60)
    print("ÉTAPE 1/3: Téléchargement des fichiers ZIP")
    print("=" * 60)
    downloaded = download_main()

    if not downloaded:
        print("Aucun fichier téléchargé. Arrêt du pipeline.")
        return False

    # Étape 2: Extraction
    print("\n" + "=" * 60)
    print("ÉTAPE 2/3: Extraction des fichiers Excel")
    print("=" * 60)
    extracted = extract_main()

    if not extracted:
        print("Aucun fichier extrait. Arrêt du pipeline.")
        return False

    # Étape 3: Import
    print("\n" + "=" * 60)
    print("ÉTAPE 3/3: Import dans PostgreSQL")
    print("=" * 60)
    stats = import_main()

    # Résumé final
    print("\n" + "=" * 60)
    print("PIPELINE TERMINÉ")
    print("=" * 60)

    return True


def print_usage():
    """Affiche l'aide d'utilisation."""
    print(__doc__)


def main():
    """Point d'entrée principal."""
    if len(sys.argv) < 2:
        # Pas d'argument: exécuter tout le pipeline
        run_full_pipeline()
        return

    command = sys.argv[1].lower()

    if command == "download":
        download_main()
    elif command == "extract":
        extract_main()
    elif command == "import":
        import_main()
    elif command == "init-db":
        init_database()
        print("Base de données initialisée.")
    elif command in ["help", "-h", "--help"]:
        print_usage()
    else:
        print(f"Commande inconnue: {command}")
        print_usage()
        sys.exit(1)


if __name__ == "__main__":
    main()
