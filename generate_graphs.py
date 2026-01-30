"""
Script pour generer et stocker les graphes decisionnels dans la base de donnees.
Traite les indications par batch et stocke les resultats.
"""
import json
import psycopg2
from datetime import datetime
from config import DB_CONFIG
from parse_limitations_ai import process_indication


def get_connection():
    return psycopg2.connect(**DB_CONFIG)


def create_graphs_table():
    """Cree la table pour stocker les graphes decisionnels."""
    conn = get_connection()
    try:
        with conn.cursor() as cur:
            cur.execute("""
                CREATE TABLE IF NOT EXISTS sl_decision_graphs (
                    id SERIAL PRIMARY KEY,
                    indication_code VARCHAR(50) UNIQUE,
                    title TEXT,
                    summary TEXT,
                    tree_json JSONB,
                    mermaid_code TEXT,
                    metadata JSONB,
                    model_used VARCHAR(50),
                    generated_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP
                )
            """)
            cur.execute("CREATE INDEX IF NOT EXISTS idx_graphs_code ON sl_decision_graphs(indication_code)")
        conn.commit()
        print("[OK] Table sl_decision_graphs creee/verifiee")
    finally:
        conn.close()


def get_indications_to_process(limit: int = None):
    """Recupere les indications qui n'ont pas encore de graphe."""
    conn = get_connection()
    try:
        cur = conn.cursor()
        query = """
            SELECT DISTINCT p.indication_code, p.limitation_fr, p.limitation_de
            FROM sl_indications_periods p
            LEFT JOIN sl_decision_graphs g ON p.indication_code = g.indication_code
            WHERE g.id IS NULL
            AND p.limitation_fr IS NOT NULL
            AND LENGTH(p.limitation_fr) > 100
        """
        if limit:
            query += f" LIMIT {limit}"

        cur.execute(query)
        return cur.fetchall()
    finally:
        conn.close()


def save_graph(indication_code: str, result: dict):
    """Sauvegarde un graphe dans la base de donnees."""
    conn = get_connection()
    try:
        with conn.cursor() as cur:
            cur.execute("""
                INSERT INTO sl_decision_graphs
                (indication_code, title, summary, tree_json, mermaid_code, metadata, model_used)
                VALUES (%s, %s, %s, %s, %s, %s, %s)
                ON CONFLICT (indication_code) DO UPDATE SET
                    title = EXCLUDED.title,
                    summary = EXCLUDED.summary,
                    tree_json = EXCLUDED.tree_json,
                    mermaid_code = EXCLUDED.mermaid_code,
                    metadata = EXCLUDED.metadata,
                    model_used = EXCLUDED.model_used,
                    generated_at = CURRENT_TIMESTAMP
            """, (
                indication_code,
                result.get('title', ''),
                result.get('summary', ''),
                json.dumps(result.get('tree', {})),
                result.get('mermaid_code', ''),
                json.dumps(result.get('metadata', {})),
                result.get('tree', {}).get('_model', 'unknown')
            ))
        conn.commit()
    finally:
        conn.close()


def get_graph(indication_code: str) -> dict | None:
    """Recupere un graphe existant depuis la base de donnees."""
    conn = get_connection()
    try:
        cur = conn.cursor()
        cur.execute("""
            SELECT indication_code, title, summary, tree_json, mermaid_code, metadata, model_used, generated_at
            FROM sl_decision_graphs
            WHERE indication_code = %s
        """, (indication_code,))
        row = cur.fetchone()
        if row:
            return {
                'indication_code': row[0],
                'title': row[1],
                'summary': row[2],
                'tree': row[3],
                'mermaid_code': row[4],
                'metadata': row[5],
                'model_used': row[6],
                'generated_at': row[7]
            }
        return None
    finally:
        conn.close()


def process_batch(limit: int = 5, verbose: bool = True):
    """
    Traite un batch d'indications et genere leurs graphes.

    Args:
        limit: Nombre d'indications a traiter
        verbose: Afficher la progression

    Returns:
        Nombre de graphes generes
    """
    indications = get_indications_to_process(limit)

    if verbose:
        print(f"Traitement de {len(indications)} indications...")

    count = 0
    for code, lim_fr, lim_de in indications:
        if verbose:
            print(f"  [{count+1}/{len(indications)}] {code}...", end=" ")

        try:
            result = process_indication(code, lim_fr, lim_de)

            if result.get('tree', {}).get('error'):
                if verbose:
                    print(f"[ERREUR] {result['tree']['error']}")
            else:
                save_graph(code, result)
                count += 1
                if verbose:
                    print(f"[OK] {result.get('title', 'Sans titre')[:50]}")

        except Exception as e:
            if verbose:
                print(f"[ERREUR] {e}")

    return count


def get_stats():
    """Affiche les statistiques des graphes generes."""
    conn = get_connection()
    try:
        cur = conn.cursor()

        cur.execute("SELECT COUNT(*) FROM sl_decision_graphs")
        total_graphs = cur.fetchone()[0]

        cur.execute("SELECT COUNT(DISTINCT indication_code) FROM sl_indications_periods WHERE limitation_fr IS NOT NULL")
        total_indications = cur.fetchone()[0]

        cur.execute("""
            SELECT model_used, COUNT(*)
            FROM sl_decision_graphs
            GROUP BY model_used
        """)
        by_model = cur.fetchall()

        print(f"\n=== Statistiques des graphes ===")
        print(f"Graphes generes: {total_graphs}/{total_indications}")
        print(f"Couverture: {100*total_graphs/total_indications:.1f}%" if total_indications > 0 else "N/A")

        if by_model:
            print(f"\nPar modele:")
            for model, count in by_model:
                print(f"  {model}: {count}")

    finally:
        conn.close()


def main():
    """Point d'entree principal."""
    import argparse

    parser = argparse.ArgumentParser(description="Genere les graphes decisionnels")
    parser.add_argument('--init', action='store_true', help="Creer la table")
    parser.add_argument('--batch', type=int, default=5, help="Nombre d'indications a traiter")
    parser.add_argument('--stats', action='store_true', help="Afficher les statistiques")
    parser.add_argument('--code', type=str, help="Traiter une indication specifique")

    args = parser.parse_args()

    if args.init:
        create_graphs_table()

    if args.stats:
        get_stats()
        return

    if args.code:
        # Traiter une indication specifique
        conn = get_connection()
        try:
            cur = conn.cursor()
            cur.execute("""
                SELECT limitation_fr, limitation_de
                FROM sl_indications_periods
                WHERE indication_code = %s
                LIMIT 1
            """, (args.code,))
            row = cur.fetchone()
            if row:
                print(f"Traitement de {args.code}...")
                result = process_indication(args.code, row[0], row[1])
                save_graph(args.code, result)
                print(f"[OK] Graphe genere: {result.get('title', 'N/A')}")
                print(f"\nMermaid:\n{result.get('mermaid_code', 'N/A')}")
            else:
                print(f"[ERREUR] Indication {args.code} non trouvee")
        finally:
            conn.close()
        return

    # Traitement par batch
    count = process_batch(args.batch)
    print(f"\n{count} graphes generes")

    get_stats()


if __name__ == "__main__":
    main()
