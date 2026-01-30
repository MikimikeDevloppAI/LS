"""
Script pour importer les donnees Excel dans PostgreSQL (Supabase)
Fusionne Indications MP (FR) avec PM Indikationen (DE) et recupere GTIN depuis Limitations_FR
"""
import re
import json
from pathlib import Path
from datetime import datetime

import pandas as pd
import psycopg2
from psycopg2.extras import execute_values

from config import DB_CONFIG, XLS_DIR, BASE_DIR


def get_connection():
    """Cree une connexion a la base de donnees PostgreSQL."""
    return psycopg2.connect(**DB_CONFIG)


def init_database():
    """Initialise le schema de la base de donnees."""
    schema_path = BASE_DIR / "sql" / "schema.sql"

    with open(schema_path, 'r', encoding='utf-8') as f:
        schema_sql = f.read()

    conn = get_connection()
    try:
        with conn.cursor() as cur:
            # Drop tables existantes pour reinitialiser
            cur.execute("DROP TABLE IF EXISTS sl_indications CASCADE")
            cur.execute("DROP TABLE IF EXISTS sl_limitations CASCADE")
            cur.execute("DROP TABLE IF EXISTS sl_snapshots CASCADE")
            cur.execute(schema_sql)
        conn.commit()
        print("[OK] Schema de base de donnees initialise")
    finally:
        conn.close()


def parse_year_month_from_filename(filename: str) -> tuple[int, int] | None:
    """Extrait l'annee et le mois d'un nom de fichier Excel."""
    patterns = [
        r'(\d{4})(\d{2})',
        r'(\d{4})[-_](\d{2})',
    ]

    for pattern in patterns:
        match = re.search(pattern, filename)
        if match:
            year = int(match.group(1))
            month = int(match.group(2))
            if 2000 <= year <= 2100 and 1 <= month <= 12:
                return (year, month)

    return None


def get_or_create_snapshot(conn, year: int, month: int, source_file: str) -> int:
    """Recupere ou cree un snapshot et retourne son ID."""
    with conn.cursor() as cur:
        cur.execute(
            "SELECT id FROM sl_snapshots WHERE year = %s AND month = %s AND source_file = %s",
            (year, month, source_file)
        )
        result = cur.fetchone()

        if result:
            return result[0]

        cur.execute(
            "INSERT INTO sl_snapshots (year, month, source_file) VALUES (%s, %s, %s) RETURNING id",
            (year, month, source_file)
        )
        snapshot_id = cur.fetchone()[0]
        conn.commit()

        return snapshot_id


def safe_json_value(value):
    """Convertit une valeur en format JSON-safe."""
    if pd.isna(value):
        return None
    if isinstance(value, (datetime, pd.Timestamp)):
        return value.isoformat()
    if isinstance(value, (int, float, str, bool)):
        return value
    return str(value)


def safe_str(value):
    """Convertit une valeur en string ou None."""
    if pd.isna(value):
        return None
    # Nettoyer les floats (ex: 21423.0 -> 21423)
    s = str(value).strip()
    if s.endswith('.0'):
        s = s[:-2]
    return s


def find_sheet(excel_file: pd.ExcelFile, patterns: list[str]) -> str | None:
    """Trouve un sheet par patterns."""
    for pattern in patterns:
        for sheet in excel_file.sheet_names:
            if pattern.lower() in sheet.lower():
                return sheet
    return None


def normalize_text(text):
    """Normalise le texte pour la comparaison."""
    if not text:
        return ""
    return str(text).lower().strip()


def import_indications(conn, snapshot_id: int, file_path: Path) -> int:
    """
    Importe les indications FR et DE fusionnees avec GTIN.
    - Indications MP: contient les indications/limitations en francais
    - PM Indikationen: contient les indications/limitations en allemand
    - Limitations_FR: contient le GTIN (matcher par Dossier OFSP + Description)
    """
    try:
        excel = pd.ExcelFile(file_path)
    except Exception as e:
        print(f"Erreur lecture Excel: {e}")
        return 0

    # Trouver les sheets
    fr_sheet = find_sheet(excel, ['Indications MP'])
    de_sheet = find_sheet(excel, ['PM Indikationen'])
    lim_sheet = find_sheet(excel, ['Limitations_FR'])

    if not fr_sheet:
        return 0

    # Lire Indications MP (FR)
    df_fr = pd.read_excel(excel, sheet_name=fr_sheet)
    df_fr.columns = [str(col).strip() for col in df_fr.columns]

    # Lire PM Indikationen (DE) si disponible
    de_by_key = {}
    if de_sheet:
        df_de = pd.read_excel(excel, sheet_name=de_sheet)
        df_de.columns = [str(col).strip() for col in df_de.columns]

        # Trouver les colonnes cles
        dossier_col_de = None
        code_col_de = None
        for col in df_de.columns:
            col_lower = col.lower()
            if 'bag' in col_lower and 'dossier' in col_lower:
                dossier_col_de = col
            elif 'indikationscode' in col_lower:
                code_col_de = col

        # Indexer par (dossier, code) pour fusion - on utilise les DEUX cles
        for _, row in df_de.iterrows():
            dossier = safe_str(row.get(dossier_col_de)) if dossier_col_de else None
            code = safe_str(row.get(code_col_de)) if code_col_de else None
            if dossier and code:
                de_by_key[(dossier, code)] = row

    # Lire Limitations_FR pour recuperer GTIN
    gtin_by_dossier_desc = {}
    if lim_sheet:
        df_lim = pd.read_excel(excel, sheet_name=lim_sheet)
        df_lim.columns = [str(col).strip() for col in df_lim.columns]

        # Trouver les colonnes
        dossier_col_lim = None
        desc_col_lim = None
        gtin_col = None
        swissmedic_col = None

        for col in df_lim.columns:
            col_lower = col.lower()
            if 'dossier' in col_lower and 'ofsp' in col_lower:
                dossier_col_lim = col
            elif 'description' in col_lower:
                desc_col_lim = col
            elif 'gtin' in col_lower:
                gtin_col = col
            elif 'swissmedic' in col_lower:
                swissmedic_col = col

        # Indexer par dossier et par (dossier, description normalisee)
        for _, row in df_lim.iterrows():
            dossier = safe_str(row.get(dossier_col_lim)) if dossier_col_lim else None
            desc = normalize_text(row.get(desc_col_lim)) if desc_col_lim else None
            gtin = safe_str(row.get(gtin_col)) if gtin_col else None
            swissmedic = safe_str(row.get(swissmedic_col)) if swissmedic_col else None

            if dossier and gtin:
                if dossier not in gtin_by_dossier_desc:
                    gtin_by_dossier_desc[dossier] = {'gtin': gtin, 'swissmedic': swissmedic}
                if desc:
                    gtin_by_dossier_desc[(dossier, desc)] = {'gtin': gtin, 'swissmedic': swissmedic}

    # Mapper les colonnes FR
    col_map_fr = {}
    for col in df_fr.columns:
        col_lower = col.lower()
        if 'dossier' in col_lower:
            col_map_fr['dossier'] = col
        elif 'indication' in col_lower and 'code' in col_lower:
            col_map_fr['code'] = col
        elif 'fabricant' in col_lower:
            col_map_fr['fabricant'] = col
        elif 'description' in col_lower:
            col_map_fr['description'] = col
        elif 'limitation' in col_lower:
            col_map_fr['limitation'] = col
        elif 'prix' in col_lower or 'mod' in col_lower:
            col_map_fr['modele_prix'] = col

    rows_to_insert = []

    for _, row_fr in df_fr.iterrows():
        dossier = safe_str(row_fr.get(col_map_fr.get('dossier')))
        code = safe_str(row_fr.get(col_map_fr.get('code')))
        desc_fr = safe_str(row_fr.get(col_map_fr.get('description')))

        # Chercher la version DE correspondante - match sur dossier ET code
        row_de = None
        if dossier and code:
            row_de = de_by_key.get((dossier, code))

        # Extraire donnees DE
        desc_de = None
        limitation_de = None
        modele_prix_de = None
        raw_data_de = None

        if row_de is not None:
            for col in row_de.index:
                col_lower = col.lower()
                if 'descr' in col_lower and 'full' in col_lower:
                    desc_de = safe_str(row_de[col])
                elif 'limitation' in col_lower:
                    limitation_de = safe_str(row_de[col])
                elif 'preismodell' in col_lower:
                    modele_prix_de = safe_str(row_de[col])
            raw_data_de = json.dumps({k: safe_json_value(v) for k, v in row_de.to_dict().items()})

        # Chercher GTIN par dossier + description
        gtin_info = None
        if dossier and desc_fr:
            gtin_info = gtin_by_dossier_desc.get((dossier, normalize_text(desc_fr)))
        if not gtin_info and dossier:
            gtin_info = gtin_by_dossier_desc.get(dossier)

        gtin = gtin_info.get('gtin') if gtin_info else None
        swissmedic_nr = gtin_info.get('swissmedic') if gtin_info else None

        data = {
            'snapshot_id': snapshot_id,
            'dossier_ofsp': dossier,
            'indication_code': code,
            'gtin': gtin,
            'swissmedic_nr': swissmedic_nr,
            'fabricant': safe_str(row_fr.get(col_map_fr.get('fabricant'))),
            'description_fr': desc_fr,
            'description_de': desc_de,
            'limitation_fr': safe_str(row_fr.get(col_map_fr.get('limitation'))),
            'limitation_de': limitation_de,
            'modele_prix_fr': safe_str(row_fr.get(col_map_fr.get('modele_prix'))),
            'modele_prix_de': modele_prix_de,
            'raw_data_fr': json.dumps({k: safe_json_value(v) for k, v in row_fr.to_dict().items()}),
            'raw_data_de': raw_data_de
        }

        rows_to_insert.append(data)

    # Insertion par batch
    if rows_to_insert:
        columns = list(rows_to_insert[0].keys())
        values = [[row.get(col) for col in columns] for row in rows_to_insert]

        with conn.cursor() as cur:
            insert_query = f"""
                INSERT INTO sl_indications ({', '.join(columns)})
                VALUES %s
            """
            template = f"({', '.join(['%s'] * len(columns))})"
            execute_values(cur, insert_query, values, template=template, page_size=1000)

        conn.commit()

    return len(rows_to_insert)


def import_excel_file(conn, file_path: Path) -> dict:
    """Importe un fichier Excel complet dans la base de donnees."""
    stats = {
        'file': file_path.name,
        'indications': 0,
        'error': None
    }

    year_month = parse_year_month_from_filename(file_path.name)
    if not year_month:
        try:
            year = int(file_path.parent.name)
            month = 1
            year_month = (year, month)
        except ValueError:
            stats['error'] = "Impossible de determiner annee/mois"
            return stats

    year, month = year_month

    try:
        snapshot_id = get_or_create_snapshot(conn, year, month, file_path.name)
        stats['indications'] = import_indications(conn, snapshot_id, file_path)
    except Exception as e:
        stats['error'] = str(e)
        conn.rollback()

    return stats


def import_all_files(years: list[int] = None) -> list[dict]:
    """Importe tous les fichiers Excel extraits dans la base de donnees."""
    all_stats = []

    conn = get_connection()

    try:
        for year_dir in sorted(XLS_DIR.iterdir()):
            if not year_dir.is_dir():
                continue

            try:
                year = int(year_dir.name)
            except ValueError:
                continue

            if years and year not in years:
                continue

            print(f"\n=== Annee {year} ===")

            for xls_file in sorted(year_dir.glob("*.xls*")):
                print(f"  Import de {xls_file.name}...", end=" ")

                stats = import_excel_file(conn, xls_file)
                all_stats.append(stats)

                if stats['error']:
                    print(f"[ERREUR] {stats['error']}")
                else:
                    print(f"[OK] indications={stats['indications']}")

    finally:
        conn.close()

    return all_stats


def main():
    """Point d'entree principal pour l'import."""
    print("=== Import des donnees dans PostgreSQL ===")

    print("\nInitialisation du schema...")
    init_database()

    print("\nImport des fichiers Excel...")
    stats = import_all_files()

    print("\n=== Resume ===")
    total_files = len(stats)
    success = sum(1 for s in stats if not s['error'])
    total_ind = sum(s['indications'] for s in stats)

    print(f"Fichiers traites: {success}/{total_files}")
    print(f"Indications importees: {total_ind}")

    return stats


if __name__ == "__main__":
    main()
