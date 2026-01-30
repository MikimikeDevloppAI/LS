# -*- coding: utf-8 -*-
"""
Extraction des phases de Cash Back par LLM (Claude Haiku)
Identifie les différentes phases de remboursement et les montants associés.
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

# Prompt système pour l'extraction des phases
SYSTEM_PROMPT = """Tu es un expert en limitations pharmaceutiques suisses (Spezialitätenliste/SL).

Ta tâche est d'analyser un texte de limitation et d'extraire les PHASES DE CASHBACK
où le laboratoire pharmaceutique rembourse l'assureur-maladie.

STRUCTURE À IDENTIFIER:
1. Y a-t-il plusieurs phases de remboursement? (ex: "les 2 premiers cycles" puis "le reste du traitement")
2. Pour chaque phase, quel est le montant ou la règle de calcul?

TYPES DE MONTANTS:
- Montant fixe: "Fr. 894.05 par boîte"
- Pourcentage: "20% du prix de fabrique"
- Par unité: "Fr. 0.50 par mg"
- Intégral: "rembourse intégralement"
- Part définie: "une part définie du prix" (montant communiqué séparément)
- Part forfaitaire: "une part forfaitaire" (montant communiqué séparément)

EXEMPLES:
- "rembourse intégralement les deux premiers cycles" → Phase 1: cycles 1-2, montant: 100%
- "puis une part du prix de fabrique" → Phase 2: suite du traitement, montant: part définie

Réponds UNIQUEMENT avec un JSON valide, sans texte avant ou après."""

USER_PROMPT_TEMPLATE = """Analyse ce texte de limitation et extrais les phases de cashback:

TEXTE DE LIMITATION:
{limitation_text}

Réponds avec ce JSON exact (sans markdown):
{{
  "has_phases": true ou false,
  "cashback_text": "le paragraphe exact qui décrit le cashback (copie le texte pertinent)",
  "phases": [
    {{
      "phase_number": 1,
      "phase_name": "description courte de la phase (ex: '2 premiers cycles', 'traitement initial', 'suite du traitement')",
      "duration": "durée ou condition (ex: '2 cycles', '6 mois', 'jusqu'à progression')" ou null,
      "amount_type": "integral" | "percentage" | "fixed_amount" | "per_unit" | "defined_part" | "forfait",
      "amount_value": "valeur exacte (ex: '100%', 'Fr. 894.05', '20%', 'Fr. 0.50 par mg')" ou null si communiqué séparément,
      "amount_description": "description du calcul si le montant n'est pas explicite",
      "condition": "condition pour obtenir le remboursement (ex: 'sur demande de l'assureur')" ou null
    }}
  ],
  "labo_name": "nom du laboratoire qui rembourse" ou null,
  "total_phases": nombre de phases identifiées
}}

Si le texte ne contient pas de cashback, retourne:
{{
  "has_phases": false,
  "cashback_text": null,
  "phases": [],
  "labo_name": null,
  "total_phases": 0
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
        ("cashback_phases", "JSONB"),
        ("cashback_text_extracted", "TEXT"),
        ("cashback_phases_count", "INTEGER"),
        ("cashback_phases_analyzed_at", "TIMESTAMP"),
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
    print("Base de données préparée avec les colonnes phases.")


def get_cashback_to_analyze(limit=None, only_unanalyzed=True):
    """Récupère les limitations avec cashback à analyser."""
    conn = get_connection()
    cur = conn.cursor()

    where_clause = "WHERE valid_to IS NULL AND cashback_detected = TRUE"
    if only_unanalyzed:
        where_clause += " AND cashback_phases_analyzed_at IS NULL"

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
            max_tokens=1000,
            system=SYSTEM_PROMPT,
            messages=[{
                "role": "user",
                "content": USER_PROMPT_TEMPLATE.format(limitation_text=limitation_text[:4000])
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
        return {"has_phases": False, "error": str(e)}
    except Exception as e:
        print(f"Erreur API: {e}")
        return {"has_phases": False, "error": str(e)}


def save_result(row_id: int, result: dict):
    """Sauvegarde le résultat dans la DB."""
    conn = get_connection()
    cur = conn.cursor()

    phases_json = json.dumps(result.get("phases", []), ensure_ascii=False)

    cur.execute("""
        UPDATE sl_indications_periods
        SET cashback_phases = %s,
            cashback_text_extracted = %s,
            cashback_phases_count = %s,
            cashback_phases_analyzed_at = %s
        WHERE id = %s
    """, (
        phases_json,
        result.get("cashback_text"),
        result.get("total_phases", 0),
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
        return (row_id, produit, indication_code, {"has_phases": False, "error": str(e)})


def process_all(limit=None, force=False, parallel=5):
    """Traite toutes les limitations avec cashback en parallèle."""
    api_key = os.getenv("ANTHROPIC_API_KEY")
    if not api_key:
        print("ERREUR: ANTHROPIC_API_KEY non configurée dans .env")
        return

    # Préparer la DB
    setup_database()

    # Récupérer les limitations avec cashback
    limitations = get_cashback_to_analyze(limit=limit, only_unanalyzed=not force)
    total = len(limitations)

    if total == 0:
        print("Aucune limitation avec cashback à analyser.")
        return

    print(f"Analyse de {total} limitations cashback avec {parallel} workers en parallèle...")

    # Préparer les arguments pour chaque tâche
    tasks = [
        (row_id, indication_code, limitation_fr, fabricant, produit, api_key)
        for row_id, indication_code, limitation_fr, fabricant, produit in limitations
    ]

    multi_phase_count = 0
    processed = 0

    # Traitement en parallèle
    with concurrent.futures.ThreadPoolExecutor(max_workers=parallel) as executor:
        futures = {executor.submit(process_one, task): task for task in tasks}

        for future in concurrent.futures.as_completed(futures):
            processed += 1
            row_id, produit, indication_code, result = future.result()

            phases_count = result.get("total_phases", 0)
            if phases_count > 1:
                multi_phase_count += 1
                phases_summary = []
                for p in result.get("phases", []):
                    phases_summary.append(f"{p.get('phase_name', '?')}: {p.get('amount_value') or p.get('amount_type', '?')}")
                print(f"[{processed}/{total}] ** MULTI-PHASE ** {produit} ({indication_code})")
                for ps in phases_summary:
                    print(f"    -> {ps}")
            elif phases_count == 1:
                phase = result.get("phases", [{}])[0]
                print(f"[{processed}/{total}] {produit} ({indication_code}) - {phase.get('amount_value') or phase.get('amount_type', 'N/A')}")
            else:
                print(f"[{processed}/{total}] {produit} ({indication_code}) - Pas de phase détectée")

    print(f"\n=== RÉSUMÉ ===")
    print(f"Total analysé: {total}")
    print(f"Multi-phases détectées: {multi_phase_count}")
    print(f"Pourcentage multi-phases: {multi_phase_count/total*100:.1f}%")


def show_results():
    """Affiche les résultats de l'analyse des phases."""
    conn = get_connection()
    cur = conn.cursor()

    # Stats globales
    cur.execute("""
        SELECT
            COUNT(*) FILTER (WHERE cashback_phases_analyzed_at IS NOT NULL) as analyzed,
            COUNT(*) FILTER (WHERE cashback_phases_count > 1) as multi_phase,
            COUNT(*) FILTER (WHERE cashback_phases_count = 1) as single_phase,
            COUNT(*) FILTER (WHERE cashback_detected = TRUE AND valid_to IS NULL) as total_cashback
        FROM sl_indications_periods
    """)
    stats = cur.fetchone()

    print(f"=== STATISTIQUES PHASES CASHBACK ===")
    print(f"Total avec cashback: {stats[3]}")
    print(f"Analysées: {stats[0]}")
    print(f"Multi-phases: {stats[1]}")
    print(f"Single-phase: {stats[2]}")

    # Produits avec multi-phases
    cur.execute("""
        SELECT
            SPLIT_PART(description_fr, ',', 1) as produit,
            indication_code,
            fabricant,
            cashback_phases_count,
            cashback_phases,
            cashback_text_extracted
        FROM sl_indications_periods
        WHERE cashback_phases_count > 1 AND valid_to IS NULL
        ORDER BY produit
    """)

    print(f"\n=== PRODUITS AVEC MULTI-PHASES ===")
    for row in cur.fetchall():
        produit, code, fabricant, count, phases_json, text = row
        print(f"\n{'='*60}")
        print(f"{produit} ({code}) - {fabricant}")
        print(f"Nombre de phases: {count}")

        if phases_json:
            phases = phases_json if isinstance(phases_json, list) else json.loads(phases_json)
            for i, phase in enumerate(phases, 1):
                print(f"\n  Phase {i}: {phase.get('phase_name', 'N/A')}")
                print(f"    Durée: {phase.get('duration', 'N/A')}")
                print(f"    Type: {phase.get('amount_type', 'N/A')}")
                print(f"    Montant: {phase.get('amount_value', 'Non spécifié')}")
                if phase.get('amount_description'):
                    print(f"    Description: {phase.get('amount_description')}")
                if phase.get('condition'):
                    print(f"    Condition: {phase.get('condition')}")

    cur.close()
    conn.close()


def export_rules():
    """Exporte les règles de cashback en format structuré."""
    conn = get_connection()
    cur = conn.cursor()

    cur.execute("""
        SELECT
            SPLIT_PART(description_fr, ',', 1) as produit,
            indication_code,
            fabricant,
            cashback_phases_count,
            cashback_phases,
            cashback_text_extracted
        FROM sl_indications_periods
        WHERE cashback_phases_analyzed_at IS NOT NULL
        AND cashback_phases_count > 0
        AND valid_to IS NULL
        ORDER BY produit, indication_code
    """)

    rules = []
    for row in cur.fetchall():
        produit, code, fabricant, count, phases_json, text = row
        phases = phases_json if isinstance(phases_json, list) else json.loads(phases_json) if phases_json else []

        rules.append({
            "produit": produit,
            "indication_code": code,
            "fabricant": fabricant,
            "phases_count": count,
            "phases": phases,
            "cashback_text": text
        })

    # Sauvegarder en JSON
    output_file = Path(__file__).parent / "cashback_rules.json"
    with open(output_file, "w", encoding="utf-8") as f:
        json.dump(rules, f, ensure_ascii=False, indent=2)

    print(f"Règles exportées dans {output_file}")
    print(f"Total: {len(rules)} produits avec règles de cashback")

    cur.close()
    conn.close()


def main():
    parser = argparse.ArgumentParser(description="Extraction LLM des phases de cashback")
    parser.add_argument("--setup", action="store_true", help="Préparer la base de données")
    parser.add_argument("--process-all", action="store_true", help="Traiter toutes les limitations avec cashback")
    parser.add_argument("--limit", type=int, help="Limiter le nombre de lignes à traiter")
    parser.add_argument("--force", action="store_true", help="Réanalyser même les lignes déjà traitées")
    parser.add_argument("--parallel", type=int, default=5, help="Nombre de workers parallèles")
    parser.add_argument("--results", action="store_true", help="Afficher les résultats")
    parser.add_argument("--export", action="store_true", help="Exporter les règles en JSON")

    args = parser.parse_args()

    if args.setup:
        setup_database()
    elif args.process_all:
        process_all(limit=args.limit, force=args.force, parallel=args.parallel)
    elif args.results:
        show_results()
    elif args.export:
        export_rules()
    else:
        parser.print_help()


if __name__ == "__main__":
    main()
