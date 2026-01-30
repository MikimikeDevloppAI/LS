"""
Script pour extraire les fichiers XLS/XLSX mensuels des archives ZIP
"""
import zipfile
import re
from pathlib import Path
from config import ZIP_DIR, XLS_DIR, YEARS


def get_month_from_filename(filename: str) -> tuple[int, int] | None:
    """
    Extrait l'année et le mois d'un nom de fichier.
    Patterns attendus:
    - Preparations_202501.xlsx
    - SL_202501.xls
    - BAG_2025_01.xlsx
    - etc.

    Returns:
        Tuple (année, mois) ou None si non trouvé
    """
    patterns = [
        r'(\d{4})(\d{2})\.xlsx?$',      # 202501.xls
        r'(\d{4})_(\d{2})\.xlsx?$',     # 2025_01.xls
        r'(\d{4})-(\d{2})\.xlsx?$',     # 2025-01.xls
    ]

    for pattern in patterns:
        match = re.search(pattern, filename, re.IGNORECASE)
        if match:
            year = int(match.group(1))
            month = int(match.group(2))
            if 1 <= month <= 12:
                return (year, month)

    return None


def is_xls_file(filename: str) -> bool:
    """Vérifie si le fichier est un fichier Excel."""
    return filename.lower().endswith(('.xls', '.xlsx'))


def extract_xls_from_zip(zip_path: Path, output_dir: Path) -> list[Path]:
    """
    Extrait tous les fichiers XLS/XLSX d'une archive ZIP.

    Args:
        zip_path: Chemin vers le fichier ZIP
        output_dir: Répertoire de destination

    Returns:
        Liste des chemins des fichiers extraits
    """
    extracted = []

    try:
        with zipfile.ZipFile(zip_path, 'r') as zf:
            for file_info in zf.infolist():
                filename = Path(file_info.filename).name

                # Ignorer les répertoires et fichiers non-Excel
                if file_info.is_dir() or not is_xls_file(filename):
                    continue

                # Extraire le fichier
                output_dir.mkdir(parents=True, exist_ok=True)

                # Lire le contenu et écrire dans le répertoire de sortie
                dest_path = output_dir / filename

                with zf.open(file_info) as source:
                    with open(dest_path, 'wb') as target:
                        target.write(source.read())

                extracted.append(dest_path)

    except zipfile.BadZipFile as e:
        print(f"Erreur: {zip_path} n'est pas un fichier ZIP valide: {e}")
    except Exception as e:
        print(f"Erreur lors de l'extraction de {zip_path}: {e}")

    return extracted


def extract_all_years(years: list[int] = None) -> dict[int, list[Path]]:
    """
    Extrait les fichiers XLS de toutes les archives ZIP pour les années spécifiées.

    Args:
        years: Liste des années à traiter. Si None, traite toutes les années.

    Returns:
        Dictionnaire {année: [liste des fichiers extraits]}
    """
    if years is None:
        years = list(YEARS)

    all_extracted = {}

    for year in years:
        zip_path = ZIP_DIR / f"BAG_xls_{year}.zip"

        if not zip_path.exists():
            print(f"Archive {zip_path.name} non trouvee, skip")
            continue

        output_dir = XLS_DIR / str(year)
        print(f"Extraction de {zip_path.name}...")

        extracted = extract_xls_from_zip(zip_path, output_dir)
        all_extracted[year] = extracted

        print(f"  [OK] {len(extracted)} fichiers Excel extraits vers {output_dir}")

    return all_extracted


def list_extracted_files() -> dict[int, list[Path]]:
    """
    Liste tous les fichiers XLS déjà extraits, organisés par année.

    Returns:
        Dictionnaire {année: [liste des fichiers]}
    """
    files_by_year = {}

    for year_dir in XLS_DIR.iterdir():
        if year_dir.is_dir() and year_dir.name.isdigit():
            year = int(year_dir.name)
            files = sorted(year_dir.glob("*.xls*"))
            if files:
                files_by_year[year] = files

    return files_by_year


def main():
    """Point d'entree principal pour l'extraction."""
    print("=== Extraction des fichiers Excel ===")
    print(f"Source: {ZIP_DIR}")
    print(f"Destination: {XLS_DIR}")
    print()

    extracted = extract_all_years()

    print()
    print("=== Resume ===")
    total_files = sum(len(files) for files in extracted.values())
    print(f"Total: {total_files} fichiers Excel extraits pour {len(extracted)} annees")

    return extracted


if __name__ == "__main__":
    main()
