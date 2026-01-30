# -*- coding: utf-8 -*-
"""
Extraction des clauses de Cash Back par LLM (Claude Haiku)
Analyse les limitations pharmaceutiques et extrait les informations de remboursement
du laboratoire vers l'assurance.
"""
import os
import json
import argparse
import psycopg2
from datetime import datetime
from pathlib import Path
from dotenv import load_dotenv
import anthropic
import concurrent.futures

# Charger les variables d'environnement
load_dotenv(Path(__file__).parent / ".env")

# Configuration DB
DB_CONFIG = {
    "host": "localhost",
    "port": 54322,
    "database": "postgres",
    "user": "postgres",
    "password": "postgres"
}

# Prompt systeme pour l'extraction
SYSTEM_PROMPT = """Tu es un expert en limitations pharmaceutiques suisses (Spezialitätenliste/SL).

Ta tâche est d'analyser un texte de limitation et de déterminer si le LABORATOIRE PHARMACEUTIQUE
(pas l'assurance) doit rembourser une partie du prix à l'assureur-maladie.

CRITÈRES DE CASHBACK (le labo rembourse l'assurance):
- Le laboratoire/titulaire d'autorisation/fabricant REMBOURSE à l'assureur-maladie
- C'est généralement sur demande de l'assureur
- Concerne un montant fixe, un pourcentage, ou un prix par unité (mg, boîte, etc.)
- Phrases types: "X SA rembourse à l'assureur-maladie", "le titulaire rembourse",
  "sur demande de l'assureur... rembourse"

NE PAS CONFONDRE AVEC:
- L'assurance qui rembourse le patient (remboursement standard)
- Les conditions de prise en charge des frais
- Les critères de remboursement du médicament par l'assurance
- "Le médicament est remboursé" (= l'assurance paie, pas cashback)

Réponds UNIQUEMENT avec un JSON valide, sans texte avant ou après."""

USER_PROMPT_TEMPLATE = """Analyse cette limitation pharmaceutique et extrais les informations de cashback:

TEXTE DE LIMITATION:
{limitation_text}

Réponds avec ce JSON exact (sans markdown):
{{
  "is_cashback": true ou false,
  "labo_name": "nom exact du laboratoire qui rembourse" ou null si pas de cashback,
  "montant": "description du montant (ex: '20% du prix de fabrique', 'Fr. 894.05 par boîte', 'Fr. 0.50 par mg')" ou null,
  "cashback_excerpt": "la phrase exacte du texte qui décrit le cashback" ou null
}}"""


def get_connection():
    """Connexion à la base de données."""
    return psycopg2.connect(**DB_CONFIG)


def setup_database():
    """Ajoute les colonnes nécessaires à la table."""
    conn = get_connection()
    cur = conn.cursor()

    # Ajouter les colonnes si elles n'existent pas
    columns = [
        ("cashback_detected", "BOOLEAN"),
        ("cashback_labo", "TEXT"),
        ("cashback_montant", "TEXT"),
        ("cashback_excerpt", "TEXT"),
        ("cashback_analyzed_at", "TIMESTAMP"),
    ]

    for col_name, col_type in columns:
        try:
            cur.execute(f"""
                ALTER TABLE sl_indications_periods
                ADD COLUMN IF NOT EXISTS {col_name} {col_type}
            """)
        except Exception as e:
            print(f"Colonne {col_name} existe déjà ou erreur: {e}")

    conn.commit()
    cur.close()
    conn.close()
    print("Base de données préparée avec les colonnes cashback.")


def get_limitations_to_analyze(limit=None, only_unanalyzed=True):
    """Récupère les limitations à analyser."""
    conn = get_connection()
    cur = conn.cursor()

    where_clause = "WHERE valid_to IS NULL AND limitation_fr IS NOT NULL"
    if only_unanalyzed:
        where_clause += " AND cashback_analyzed_at IS NULL"

    limit_clause = f"LIMIT {limit}" if limit else ""

    cur.execute(f"""
        SELECT id, indication_code, limitation_fr, fabricant,
               SPLIT_PART(description_fr, ',', 1) as produit
        FROM sl_indications_periods
        {where_clause}
        ORDER BY indication_code
        {limit_clause}
    """)

    results = cur.fetchall()
    cur.close()
    conn.close()
    return results


def analyze_with_llm(limitation_text: str, api_key: str) -> dict:
    """Analyse une limitation avec Claude Haiku."""
    client = anthropic.Anthropic(api_key=api_key)

    try:
        response = client.messages.create(
            model="claude-3-haiku-20240307",
            max_tokens=500,
            system=SYSTEM_PROMPT,
            messages=[{
                "role": "user",
                "content": USER_PROMPT_TEMPLATE.format(limitation_text=limitation_text[:3000])
            }]
        )

        content = response.content[0].text.strip()

        # Nettoyer le JSON si nécessaire
        if content.startswith("```json"):
            content = content[7:]
        if content.startswith("```"):
            content = content[3:]
        if content.endswith("```"):
            content = content[:-3]
        content = content.strip()

        return json.loads(content)

    except json.JSONDecodeError as e:
        print(f"Erreur JSON: {e}")
        print(f"Contenu reçu: {content[:200]}")
        return {"is_cashback": False, "error": str(e)}
    except Exception as e:
        print(f"Erreur API: {e}")
        return {"is_cashback": False, "error": str(e)}


def save_result(row_id: int, result: dict):
    """Sauvegarde le résultat dans la DB."""
    conn = get_connection()
    cur = conn.cursor()

    cur.execute("""
        UPDATE sl_indications_periods
        SET cashback_detected = %s,
            cashback_labo = %s,
            cashback_montant = %s,
            cashback_excerpt = %s,
            cashback_analyzed_at = %s
        WHERE id = %s
    """, (
        result.get("is_cashback", False),
        result.get("labo_name"),
        result.get("montant"),
        result.get("cashback_excerpt"),
        datetime.now(),
        row_id
    ))

    conn.commit()
    cur.close()
    conn.close()


def process_one(args):
    """Traite une seule limitation (pour le parallélisme)."""
    row_id, indication_code, limitation_fr, fabricant, produit, api_key = args
    try:
        result = analyze_with_llm(limitation_fr, api_key)
        save_result(row_id, result)
        return (row_id, produit, indication_code, result)
    except Exception as e:
        return (row_id, produit, indication_code, {"is_cashback": False, "error": str(e)})


def process_all(limit=None, force=False, parallel=5):
    """Traite toutes les limitations en parallèle."""
    api_key = os.getenv("ANTHROPIC_API_KEY")
    if not api_key:
        print("ERREUR: ANTHROPIC_API_KEY non configurée dans .env")
        return

    # Préparer la DB
    setup_database()

    # Récupérer les limitations
    limitations = get_limitations_to_analyze(limit=limit, only_unanalyzed=not force)
    total = len(limitations)

    if total == 0:
        print("Aucune limitation à analyser.")
        return

    print(f"Analyse de {total} limitations avec {parallel} workers en parallèle...")

    # Préparer les arguments pour chaque tâche
    tasks = [
        (row_id, indication_code, limitation_fr, fabricant, produit, api_key)
        for row_id, indication_code, limitation_fr, fabricant, produit in limitations
    ]

    cashback_count = 0
    processed = 0

    # Traitement en parallèle
    with concurrent.futures.ThreadPoolExecutor(max_workers=parallel) as executor:
        futures = {executor.submit(process_one, task): task for task in tasks}

        for future in concurrent.futures.as_completed(futures):
            processed += 1
            row_id, produit, indication_code, result = future.result()

            if result.get("is_cashback"):
                cashback_count += 1
                print(f"[{processed}/{total}] ✓ CASHBACK - {produit} ({indication_code}) - {result.get('labo_name', 'N/A')}")
            else:
                print(f"[{processed}/{total}] ✗ {produit} ({indication_code})")

    print(f"\n=== RÉSUMÉ ===")
    print(f"Total analysé: {total}")
    print(f"Cashback détecté: {cashback_count}")
    print(f"Pourcentage: {cashback_count/total*100:.1f}%")


def show_results():
    """Affiche les résultats de l'analyse."""
    conn = get_connection()
    cur = conn.cursor()

    # Stats globales
    cur.execute("""
        SELECT
            COUNT(*) FILTER (WHERE cashback_analyzed_at IS NOT NULL) as analyzed,
            COUNT(*) FILTER (WHERE cashback_detected = TRUE) as cashback_count,
            COUNT(*) FILTER (WHERE valid_to IS NULL) as active_total
        FROM sl_indications_periods
    """)
    stats = cur.fetchone()

    print(f"=== STATISTIQUES CASHBACK ===")
    print(f"Limitations actives: {stats[2]}")
    print(f"Analysées: {stats[0]}")
    print(f"Avec cashback: {stats[1]}")
    if stats[0] > 0:
        print(f"Taux de cashback: {stats[1]/stats[0]*100:.1f}%")

    # Liste des produits avec cashback
    cur.execute("""
        SELECT
            SPLIT_PART(description_fr, ',', 1) as produit,
            indication_code,
            cashback_labo,
            cashback_montant,
            cashback_excerpt
        FROM sl_indications_periods
        WHERE cashback_detected = TRUE AND valid_to IS NULL
        ORDER BY produit
    """)

    print(f"\n=== PRODUITS AVEC CASHBACK ===")
    for row in cur.fetchall():
        print(f"\n{row[0]} ({row[1]})")
        print(f"  Labo: {row[2]}")
        print(f"  Montant: {row[3]}")
        if row[4]:
            print(f"  Extrait: {row[4][:100]}...")

    cur.close()
    conn.close()


def main():
    parser = argparse.ArgumentParser(description="Extraction LLM des cashbacks")
    parser.add_argument("--setup", action="store_true", help="Préparer la base de données")
    parser.add_argument("--process-all", action="store_true", help="Traiter toutes les limitations")
    parser.add_argument("--limit", type=int, help="Limiter le nombre de lignes à traiter")
    parser.add_argument("--force", action="store_true", help="Réanalyser même les lignes déjà traitées")
    parser.add_argument("--results", action="store_true", help="Afficher les résultats")

    args = parser.parse_args()

    if args.setup:
        setup_database()
    elif args.process_all:
        process_all(limit=args.limit, force=args.force)
    elif args.results:
        show_results()
    else:
        parser.print_help()


if __name__ == "__main__":
    main()
