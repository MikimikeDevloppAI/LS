"""
Script pour télécharger les fichiers ZIP de la Spezialitätenliste
"""
import requests
from pathlib import Path
from tqdm import tqdm
from config import ZIP_URLS, ZIP_DIR


def download_file(url: str, dest_path: Path) -> bool:
    """
    Télécharge un fichier depuis une URL vers un chemin de destination.
    Affiche une barre de progression.
    """
    try:
        response = requests.get(url, stream=True)
        response.raise_for_status()

        total_size = int(response.headers.get('content-length', 0))

        with open(dest_path, 'wb') as f:
            with tqdm(total=total_size, unit='B', unit_scale=True, desc=dest_path.name) as pbar:
                for chunk in response.iter_content(chunk_size=8192):
                    if chunk:
                        f.write(chunk)
                        pbar.update(len(chunk))

        return True
    except requests.RequestException as e:
        print(f"Erreur lors du téléchargement de {url}: {e}")
        return False


def download_all_zips(years: list[int] = None, force: bool = False) -> dict[int, Path]:
    """
    Télécharge tous les fichiers ZIP pour les années spécifiées.

    Args:
        years: Liste des années à télécharger. Si None, télécharge toutes les années.
        force: Si True, retélécharge même si le fichier existe déjà.

    Returns:
        Dictionnaire {année: chemin_du_fichier} pour les fichiers téléchargés avec succès.
    """
    if years is None:
        years = list(ZIP_URLS.keys())

    downloaded = {}

    for year in years:
        if year not in ZIP_URLS:
            print(f"Année {year} non disponible")
            continue

        url = ZIP_URLS[year]
        dest_path = ZIP_DIR / f"BAG_xls_{year}.zip"

        if dest_path.exists() and not force:
            print(f"{dest_path.name} existe deja, skip (utilisez force=True pour retelecharger)")
            downloaded[year] = dest_path
            continue

        print(f"Telechargement de {url}...")
        if download_file(url, dest_path):
            downloaded[year] = dest_path
            print(f"[OK] {dest_path.name} telecharge avec succes")
        else:
            print(f"[ERREUR] Echec du telechargement pour {year}")

    return downloaded


def main():
    """Point d'entree principal pour le telechargement."""
    print("=== Telechargement des fichiers Spezialitaetenliste ===")
    print(f"Repertoire de destination: {ZIP_DIR}")
    print()

    downloaded = download_all_zips()

    print()
    print(f"=== Resume ===")
    print(f"Fichiers telecharges/disponibles: {len(downloaded)}/{len(ZIP_URLS)}")

    return downloaded


if __name__ == "__main__":
    main()
