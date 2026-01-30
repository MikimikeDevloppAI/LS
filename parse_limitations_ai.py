"""
Script pour extraire les arbres de decision des limitations via IA (Claude).
Transforme le texte libre des limitations en structure JSON pour graphes decisionnels.
"""
import os
import json
import hashlib
from pathlib import Path
import anthropic

# Cache local pour eviter les appels API repetitifs
CACHE_DIR = Path(__file__).parent / "data" / "ai_cache"
CACHE_DIR.mkdir(parents=True, exist_ok=True)


def get_cache_key(text: str) -> str:
    """Genere une cle de cache basee sur le hash du texte."""
    return hashlib.md5(text.encode()).hexdigest()


def load_from_cache(cache_key: str) -> dict | None:
    """Charge un resultat depuis le cache."""
    cache_file = CACHE_DIR / f"{cache_key}.json"
    if cache_file.exists():
        with open(cache_file, 'r', encoding='utf-8') as f:
            return json.load(f)
    return None


def save_to_cache(cache_key: str, data: dict):
    """Sauvegarde un resultat dans le cache."""
    cache_file = CACHE_DIR / f"{cache_key}.json"
    with open(cache_file, 'w', encoding='utf-8') as f:
        json.dump(data, f, ensure_ascii=False, indent=2)


SYSTEM_PROMPT = """Tu es un expert en analyse de textes medicaux et reglementaires suisses.
Ta tache est d'extraire les conditions de remboursement d'un medicament et de les structurer en arbre de decision.

Analyse le texte de limitation et extrait:
1. Les CONDITIONS d'eligibilite (age, diagnostic, mutations, stades, etc.)
2. Les PREREQUIS obligatoires (examens, consultations, etc.)
3. Les CRITERES cliniques (seuils, scores, etc.)
4. La DUREE du traitement
5. Les informations de REMBOURSEMENT (si presentes)

Retourne UNIQUEMENT un JSON valide (sans texte avant ou apres) avec cette structure:
{
    "title": "Titre court de l'indication",
    "summary": "Resume en 1-2 phrases",
    "nodes": [
        {
            "id": "n1",
            "type": "condition",
            "label": "Question ou condition",
            "description": "Details optionnels"
        }
    ],
    "edges": [
        {
            "from": "n1",
            "to": "n2",
            "label": "Oui"
        }
    ],
    "metadata": {
        "duree_traitement": "jusqu'a progression",
        "remboursement": { "montant": "...", "pourcentage": "..." },
        "code_indication": "..."
    }
}

Types de noeuds possibles:
- "condition": question/condition a verifier (losange)
- "action": action a effectuer (rectangle)
- "info": information complementaire (ovale)
- "end": fin du parcours - eligible ou non eligible (double rectangle)

Regles importantes:
- Le premier noeud doit etre la condition principale d'eligibilite
- Chaque branche "Non" doit mener a un noeud "Non eligible" (type: end)
- Les branches "Oui" continuent vers les conditions suivantes
- Le dernier noeud positif doit etre "Eligible au remboursement" (type: end)
- Utilise des labels courts et clairs (max 50 caracteres)
- Maximum 10-15 noeuds pour garder le graphe lisible
- Les labels des edges sont: "Oui", "Non", ou une condition specifique courte
"""


def extract_decision_tree(limitation_text: str, use_cache: bool = True) -> dict:
    """
    Extrait un arbre de decision depuis le texte de limitation.

    Args:
        limitation_text: Le texte de la limitation en francais
        use_cache: Utiliser le cache local (defaut: True)

    Returns:
        dict avec la structure de l'arbre de decision
    """
    if not limitation_text or len(limitation_text.strip()) < 50:
        return {
            "error": "Texte trop court",
            "title": "N/A",
            "nodes": [],
            "edges": []
        }

    # Verifier le cache
    cache_key = get_cache_key(limitation_text)
    if use_cache:
        cached = load_from_cache(cache_key)
        if cached:
            cached["_cached"] = True
            return cached

    # Appel API Claude
    api_key = os.getenv("ANTHROPIC_API_KEY")
    client = anthropic.Anthropic(api_key=api_key)

    try:
        response = client.messages.create(
            model="claude-sonnet-4-20250514",
            max_tokens=4000,
            system=SYSTEM_PROMPT,
            messages=[
                {
                    "role": "user",
                    "content": f"Analyse cette limitation et extrait l'arbre de decision. Retourne UNIQUEMENT le JSON:\n\n{limitation_text}"
                }
            ]
        )

        # Extraire le contenu de la reponse
        content = response.content[0].text

        # Nettoyer le JSON (enlever les balises markdown si presentes)
        content = content.strip()
        if content.startswith("```json"):
            content = content[7:]
        if content.startswith("```"):
            content = content[3:]
        if content.endswith("```"):
            content = content[:-3]
        content = content.strip()

        # Parser le JSON
        result = json.loads(content)
        result["_model"] = "claude-sonnet-4"
        result["_cached"] = False

        # Sauvegarder dans le cache
        if use_cache:
            save_to_cache(cache_key, result)

        return result

    except json.JSONDecodeError as e:
        return {
            "error": f"Erreur de parsing JSON: {e}",
            "title": "Erreur d'extraction",
            "nodes": [],
            "edges": [],
            "raw_response": content if 'content' in dir() else None
        }
    except Exception as e:
        return {
            "error": str(e),
            "title": "Erreur d'extraction",
            "nodes": [],
            "edges": []
        }


def generate_mermaid(tree: dict) -> str:
    """
    Convertit un arbre de decision en code Mermaid.

    Args:
        tree: Structure JSON de l'arbre

    Returns:
        Code Mermaid pour le graphe
    """
    if not tree.get("nodes"):
        return "graph TD\n    A[Pas de donnees]"

    lines = ["graph TD"]

    # Definir les styles selon le type
    node_shapes = {
        "condition": ("{", "}"),      # Losange
        "action": ("[", "]"),          # Rectangle
        "info": ("([", "])"),          # Stade
        "end": ("[[", "]]")            # Rectangle double
    }

    # Generer les noeuds
    for node in tree["nodes"]:
        node_id = node["id"]
        # Nettoyer le label pour Mermaid
        label = node["label"].replace('"', "'").replace('\n', ' ')
        # Remplacer les caracteres speciaux qui posent probleme
        label = label.replace('≥', '>=').replace('≤', '<=')
        label = label.replace('≠', '!=').replace('±', '+/-')
        label = label.replace('°', ' deg').replace('µ', 'u')
        node_type = node.get("type", "condition")
        left, right = node_shapes.get(node_type, ("[", "]"))
        lines.append(f"    {node_id}{left}\"{label}\"{right}")

    # Generer les aretes
    for edge in tree.get("edges", []):
        from_id = edge["from"]
        to_id = edge["to"]
        label = edge.get("label", "").replace('"', "'")

        if label:
            lines.append(f"    {from_id} -->|\"{label}\"| {to_id}")
        else:
            lines.append(f"    {from_id} --> {to_id}")

    # Ajouter les styles
    lines.append("")
    lines.append("    %% Styles")
    lines.append("    classDef condition fill:#e1f5fe,stroke:#01579b")
    lines.append("    classDef action fill:#fff3e0,stroke:#e65100")
    lines.append("    classDef end_yes fill:#c8e6c9,stroke:#2e7d32")
    lines.append("    classDef end_no fill:#ffcdd2,stroke:#c62828")

    # Appliquer les styles aux noeuds
    for node in tree["nodes"]:
        node_id = node["id"]
        node_type = node.get("type", "condition")
        if node_type == "condition":
            lines.append(f"    class {node_id} condition")
        elif node_type == "action":
            lines.append(f"    class {node_id} action")
        elif node_type == "end":
            label_lower = node["label"].lower()
            if "non" in label_lower or "exclu" in label_lower or "ineligible" in label_lower:
                lines.append(f"    class {node_id} end_no")
            else:
                lines.append(f"    class {node_id} end_yes")

    return "\n".join(lines)


def process_indication(indication_code: str, limitation_fr: str, limitation_de: str = None) -> dict:
    """
    Traite une indication complete et genere l'arbre + Mermaid.

    Args:
        indication_code: Code de l'indication
        limitation_fr: Texte de la limitation en francais
        limitation_de: Texte de la limitation en allemand (optionnel)

    Returns:
        dict avec tree, mermaid_code, et metadata
    """
    # Extraire l'arbre depuis le texte francais
    tree = extract_decision_tree(limitation_fr)

    # Generer le code Mermaid
    mermaid_code = generate_mermaid(tree)

    return {
        "indication_code": indication_code,
        "tree": tree,
        "mermaid_code": mermaid_code,
        "title": tree.get("title", ""),
        "summary": tree.get("summary", ""),
        "metadata": tree.get("metadata", {})
    }


# Test standalone
if __name__ == "__main__":
    # Exemple de test
    test_limitation = """
    Après l'accord de prise en charge de l'assureur et l'évaluation préalable par le médecin-conseil
    pour le traitement des patients atteints de mucoviscidose âgés de 2 ans et plus,
    homozygotes pour la mutation F508del dans le gène CFTR.

    La mutation doit avoir été constatée avec une procédure de test validée.

    Utilisation uniquement chez les patientes et les patients avec:
    • un conseil diététique avant le début du traitement ET
    • une physiothérapie respiratoire et une thérapie par inhalation existantes et à poursuivre ET
    • un VEMS < 90% avant le début du traitement OU
    • plusieurs exacerbations pulmonaires par an OU
    • l'administration régulière d'antibiotiques OU
    • des lésions pulmonaires prouvées par procédé d'imagerie (CT ou IRM).
    """

    print("Test d'extraction d'arbre de decision avec Claude...")
    print("=" * 60)

    # Verifier si ANTHROPIC_API_KEY est configure
    if not os.getenv("ANTHROPIC_API_KEY"):
        print("[ERREUR] Variable ANTHROPIC_API_KEY non configuree")
        print("Configurez-la avec: set ANTHROPIC_API_KEY=votre_cle")
    else:
        result = process_indication("TEST001", test_limitation)
        if result.get('tree', {}).get('error'):
            print(f"[ERREUR] {result['tree']['error']}")
        else:
            print(f"Titre: {result['title']}")
            print(f"Resume: {result['summary']}")
            print()
            print("Code Mermaid:")
            print(result['mermaid_code'])
