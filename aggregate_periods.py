"""
Script pour agreger les indications par periode de validite.
Regroupe les mois consecutifs ou les limitations FR/DE n'ont pas change.
"""
import psycopg2
from psycopg2.extras import execute_values
from config import DB_CONFIG


def get_connection():
    return psycopg2.connect(**DB_CONFIG)


def create_aggregated_table():
    """Cree la table des indications agregees par periode."""
    conn = get_connection()
    try:
        with conn.cursor() as cur:
            # Supprimer et recreer la table
            cur.execute("DROP TABLE IF EXISTS sl_indications_periods CASCADE")
            cur.execute("""
                CREATE TABLE sl_indications_periods (
                    id SERIAL PRIMARY KEY,

                    -- Identifiants
                    dossier_ofsp VARCHAR(50),
                    indication_code VARCHAR(50),
                    gtin VARCHAR(20),
                    swissmedic_nr VARCHAR(50),

                    -- Informations produit
                    fabricant VARCHAR(255),
                    description_fr TEXT,
                    description_de TEXT,

                    -- Indications/Limitations
                    limitation_fr TEXT,
                    limitation_de TEXT,

                    -- Modele de prix
                    modele_prix_fr VARCHAR(100),
                    modele_prix_de VARCHAR(100),

                    -- Periode de validite
                    valid_from DATE NOT NULL,
                    valid_to DATE,

                    created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP
                )
            """)

            # Index
            cur.execute("CREATE INDEX idx_periods_dossier ON sl_indications_periods(dossier_ofsp)")
            cur.execute("CREATE INDEX idx_periods_code ON sl_indications_periods(indication_code)")
            cur.execute("CREATE INDEX idx_periods_gtin ON sl_indications_periods(gtin)")
            cur.execute("CREATE INDEX idx_periods_valid ON sl_indications_periods(valid_from, valid_to)")

        conn.commit()
        print("[OK] Table sl_indications_periods creee")
    finally:
        conn.close()


def get_all_indication_keys(cur):
    """Recupere toutes les cles uniques (dossier, code)."""
    cur.execute("""
        SELECT DISTINCT dossier_ofsp, indication_code
        FROM sl_indications
        WHERE dossier_ofsp IS NOT NULL AND indication_code IS NOT NULL
        ORDER BY dossier_ofsp, indication_code
    """)
    return cur.fetchall()


def get_indication_history(cur, dossier, code):
    """
    Recupere l'historique d'une indication triee par date.
    Retourne les donnees avec la date du snapshot.
    """
    cur.execute("""
        SELECT
            i.dossier_ofsp,
            i.indication_code,
            i.gtin,
            i.swissmedic_nr,
            i.fabricant,
            i.description_fr,
            i.description_de,
            i.limitation_fr,
            i.limitation_de,
            i.modele_prix_fr,
            i.modele_prix_de,
            s.year,
            s.month,
            s.source_file
        FROM sl_indications i
        JOIN sl_snapshots s ON s.id = i.snapshot_id
        WHERE i.dossier_ofsp = %s AND i.indication_code = %s
        ORDER BY s.year, s.month, s.source_file
    """, (dossier, code))
    return cur.fetchall()


def make_date(year, month, day=1):
    """Cree une date a partir de year/month."""
    return f"{year}-{month:02d}-{day:02d}"


def aggregate_indications():
    """
    Parcourt toutes les indications et les agrege par periode.
    Une nouvelle periode commence quand limitation_fr ou limitation_de change.
    """
    conn = get_connection()

    try:
        cur = conn.cursor()

        # Recuperer toutes les cles uniques
        keys = get_all_indication_keys(cur)
        print(f"Traitement de {len(keys)} indications uniques...")

        periods_to_insert = []

        for i, (dossier, code) in enumerate(keys):
            if i % 100 == 0:
                print(f"  Progression: {i}/{len(keys)}")

            # Recuperer l'historique
            history = get_indication_history(cur, dossier, code)

            if not history:
                continue

            # Agreger par periode
            current_period = None

            for row in history:
                (dossier_ofsp, indication_code, gtin, swissmedic_nr,
                 fabricant, desc_fr, desc_de, lim_fr, lim_de,
                 prix_fr, prix_de, year, month, source_file) = row

                snapshot_date = make_date(year, month)

                # Signature de la limitation (pour detecter les changements)
                signature = (lim_fr, lim_de)

                if current_period is None:
                    # Premiere periode
                    current_period = {
                        'dossier_ofsp': dossier_ofsp,
                        'indication_code': indication_code,
                        'gtin': gtin,
                        'swissmedic_nr': swissmedic_nr,
                        'fabricant': fabricant,
                        'description_fr': desc_fr,
                        'description_de': desc_de,
                        'limitation_fr': lim_fr,
                        'limitation_de': lim_de,
                        'modele_prix_fr': prix_fr,
                        'modele_prix_de': prix_de,
                        'valid_from': snapshot_date,
                        'valid_to': None,
                        'signature': signature
                    }
                elif current_period['signature'] != signature:
                    # Changement detecte - fermer la periode precedente
                    current_period['valid_to'] = snapshot_date
                    periods_to_insert.append(current_period)

                    # Ouvrir nouvelle periode
                    current_period = {
                        'dossier_ofsp': dossier_ofsp,
                        'indication_code': indication_code,
                        'gtin': gtin,
                        'swissmedic_nr': swissmedic_nr,
                        'fabricant': fabricant,
                        'description_fr': desc_fr,
                        'description_de': desc_de,
                        'limitation_fr': lim_fr,
                        'limitation_de': lim_de,
                        'modele_prix_fr': prix_fr,
                        'modele_prix_de': prix_de,
                        'valid_from': snapshot_date,
                        'valid_to': None,
                        'signature': signature
                    }
                else:
                    # Pas de changement - mettre a jour les infos (GTIN peut changer)
                    if gtin and not current_period['gtin']:
                        current_period['gtin'] = gtin

            # Ajouter la derniere periode (toujours valide)
            if current_period:
                periods_to_insert.append(current_period)

        print(f"\nInsertion de {len(periods_to_insert)} periodes...")

        # Inserer les periodes
        if periods_to_insert:
            columns = ['dossier_ofsp', 'indication_code', 'gtin', 'swissmedic_nr',
                      'fabricant', 'description_fr', 'description_de',
                      'limitation_fr', 'limitation_de', 'modele_prix_fr', 'modele_prix_de',
                      'valid_from', 'valid_to']

            values = []
            for p in periods_to_insert:
                values.append([p.get(col) for col in columns])

            insert_query = f"""
                INSERT INTO sl_indications_periods ({', '.join(columns)})
                VALUES %s
            """
            template = f"({', '.join(['%s'] * len(columns))})"
            execute_values(cur, insert_query, values, template=template, page_size=1000)

        conn.commit()
        print(f"[OK] {len(periods_to_insert)} periodes inserees")

        return len(periods_to_insert)

    finally:
        conn.close()


def show_stats():
    """Affiche des statistiques sur les periodes."""
    conn = get_connection()
    try:
        cur = conn.cursor()

        cur.execute("SELECT COUNT(*) FROM sl_indications_periods")
        total = cur.fetchone()[0]

        cur.execute("SELECT COUNT(*) FROM sl_indications_periods WHERE valid_to IS NULL")
        actives = cur.fetchone()[0]

        cur.execute("""
            SELECT COUNT(DISTINCT (dossier_ofsp, indication_code))
            FROM sl_indications_periods
        """)
        unique = cur.fetchone()[0]

        print(f"\n=== Statistiques ===")
        print(f"Total periodes: {total}")
        print(f"Periodes actives (sans date de fin): {actives}")
        print(f"Indications uniques: {unique}")
        print(f"Moyenne periodes par indication: {total/unique:.1f}" if unique > 0 else "")

        # Exemple
        cur.execute("""
            SELECT dossier_ofsp, indication_code, valid_from, valid_to,
                   LEFT(limitation_fr, 50) as lim_fr
            FROM sl_indications_periods
            WHERE dossier_ofsp = (
                SELECT dossier_ofsp FROM sl_indications_periods
                GROUP BY dossier_ofsp
                HAVING COUNT(*) > 1
                LIMIT 1
            )
            ORDER BY valid_from
            LIMIT 5
        """)

        rows = cur.fetchall()
        if rows:
            print(f"\nExemple d'indication avec plusieurs periodes:")
            for row in rows:
                print(f"  {row[0]}/{row[1]}: {row[2]} -> {row[3] or 'actif'}")
                print(f"    Limitation: {row[4]}...")

    finally:
        conn.close()


def main():
    print("=== Agregation des indications par periode ===\n")

    print("Creation de la table...")
    create_aggregated_table()

    print("\nAgregation des donnees...")
    aggregate_indications()

    show_stats()


if __name__ == "__main__":
    main()
