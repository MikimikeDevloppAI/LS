"""
Interface Streamlit pour naviguer dans les indications SL
"""
import streamlit as st
import pandas as pd
import psycopg2
import json
import os
import re
from collections import Counter
from datetime import datetime
from pathlib import Path
from dotenv import load_dotenv
from streamlit_mermaid import st_mermaid

# Charger les variables d'environnement depuis .env
load_dotenv(Path(__file__).parent / ".env")

# Configuration de la page
st.set_page_config(
    page_title="SL Indications Browser",
    page_icon="💊",
    layout="wide",
    initial_sidebar_state="expanded"
)

# CSS personnalise
st.markdown("""
<style>
    .main-header {
        font-size: 2.5rem;
        font-weight: 700;
        color: #1E3A5F;
        margin-bottom: 0.5rem;
    }
    .sub-header {
        font-size: 1.1rem;
        color: #666;
        margin-bottom: 2rem;
    }
    .metric-card {
        background: linear-gradient(135deg, #667eea 0%, #764ba2 100%);
        padding: 1.5rem;
        border-radius: 10px;
        color: white;
        text-align: center;
    }
    .metric-value {
        font-size: 2rem;
        font-weight: bold;
    }
    .metric-label {
        font-size: 0.9rem;
        opacity: 0.9;
    }
    .limitation-box {
        background: #f8f9fa;
        border-left: 4px solid #667eea;
        padding: 1rem;
        margin: 0.5rem 0;
        border-radius: 0 8px 8px 0;
    }
    .limitation-box-de {
        border-left-color: #e74c3c;
    }
    .period-badge {
        display: inline-block;
        background: #e8f4f8;
        color: #1E3A5F;
        padding: 0.3rem 0.8rem;
        border-radius: 20px;
        font-size: 0.85rem;
        margin: 0.2rem;
    }
    .active-badge {
        background: #d4edda;
        color: #155724;
    }
    .expired-badge {
        background: #f8d7da;
        color: #721c24;
    }
</style>
""", unsafe_allow_html=True)

# Configuration DB
DB_CONFIG = {
    "host": "localhost",
    "port": 54322,
    "database": "postgres",
    "user": "postgres",
    "password": "postgres"
}

@st.cache_resource
def get_connection():
    return psycopg2.connect(**DB_CONFIG)

@st.cache_data(ttl=300)
def load_data():
    """Charge toutes les donnees."""
    conn = get_connection()
    df = pd.read_sql("""
        SELECT * FROM sl_indications_periods
        ORDER BY dossier_ofsp, indication_code, valid_from
    """, conn)
    return df

@st.cache_data(ttl=300)
def get_stats():
    """Recupere les statistiques."""
    conn = get_connection()
    cur = conn.cursor()

    stats = {}

    cur.execute("SELECT COUNT(*) FROM sl_indications_periods")
    stats['total_periods'] = cur.fetchone()[0]

    cur.execute("SELECT COUNT(*) FROM sl_indications_periods WHERE valid_to IS NULL")
    stats['active_periods'] = cur.fetchone()[0]

    cur.execute("SELECT COUNT(DISTINCT indication_code) FROM sl_indications_periods")
    stats['unique_indications'] = cur.fetchone()[0]

    cur.execute("SELECT COUNT(DISTINCT fabricant) FROM sl_indications_periods WHERE fabricant IS NOT NULL")
    stats['fabricants'] = cur.fetchone()[0]

    cur.execute("SELECT COUNT(*) FROM sl_indications_periods WHERE cashback_detected = TRUE AND valid_to IS NULL")
    stats['cashback'] = cur.fetchone()[0]

    return stats

@st.cache_data(ttl=300)
def get_fabricants():
    """Liste des fabricants."""
    conn = get_connection()
    df = pd.read_sql("""
        SELECT DISTINCT fabricant
        FROM sl_indications_periods
        WHERE fabricant IS NOT NULL
        ORDER BY fabricant
    """, conn)
    return df['fabricant'].tolist()

def format_date(d):
    if pd.isna(d) or d is None:
        return "Actif"
    return d.strftime("%d.%m.%Y") if hasattr(d, 'strftime') else str(d)


def get_decision_graph(indication_code: str) -> dict | None:
    """Recupere un graphe decisionnel depuis la DB."""
    conn = get_connection()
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


def generate_graph_on_demand(indication_code: str, limitation_fr: str) -> dict | None:
    """Genere un graphe a la demande via l'API OpenAI."""
    try:
        from parse_limitations_ai import process_indication
        from generate_graphs import save_graph

        result = process_indication(indication_code, limitation_fr)
        if not result.get('tree', {}).get('error'):
            save_graph(indication_code, result)
            return result
        return None
    except Exception as e:
        st.error(f"Erreur de generation: {e}")
        return None


def get_unique_indications():
    """Recupere la liste des codes d'indication uniques."""
    conn = get_connection()
    df = pd.read_sql("""
        SELECT DISTINCT indication_code, description_fr, limitation_fr
        FROM sl_indications_periods
        WHERE limitation_fr IS NOT NULL AND LENGTH(limitation_fr) > 100
        ORDER BY indication_code
    """, conn)
    return df


@st.cache_data(ttl=300)
def get_product_matrix(active_only: bool = True):
    """Recupere les donnees pour la matrice produit hierarchique."""
    conn = get_connection()
    where_clause = "WHERE valid_to IS NULL" if active_only else ""
    df = pd.read_sql(f"""
        SELECT
            SPLIT_PART(description_fr, ',', 1) as produit,
            indication_code,
            gtin,
            description_fr,
            limitation_fr,
            fabricant
        FROM sl_indications_periods
        {where_clause}
        ORDER BY produit, indication_code, gtin
    """, conn)
    return df


# Patterns pour detecter les cash back (optimises)
CASHBACK_PATTERNS = [
    (r'rembourse\s+[àa]\s+l.assureur', 'Labo rembourse assureur'),
    (r'titulaire.*rembourse', 'Titulaire rembourse'),
    (r'prix\s+de\s+fabrique', 'Prix de fabrique'),
    (r'prix\s+d.part\s+usine', 'Prix depart usine'),
    (r'part\s+forfaitaire', 'Part forfaitaire'),
    (r'part\s+d.finie', 'Part definie'),
    (r'sur\s+.*demande.*assureur', 'Sur demande assureur'),
    (r'd.s\s+sa\s+premi.re\s+demande', 'Des premiere demande'),
    (r'Fr\.\s*\d+.*par\s+mg', 'Fr par mg'),
    (r'Fr\.\s*\d+.*par\s+bo.te', 'Fr par boite'),
    (r'Fr\.\s*\d+.*pour\s+chaque', 'Fr pour chaque'),
    (r'TVA\s+ne\s+peut\s+pas', 'TVA ne peut pas'),
    (r'[A-Z][a-z]+(-[A-Z][a-z]+)?\s+(SA|AG)\s+rembourse', 'Labo SA/AG rembourse'),
]


@st.cache_data(ttl=300)
def get_cashback_products():
    """Identifie les produits avec mecanisme de cash back (depuis la DB)."""
    conn = get_connection()
    df = pd.read_sql("""
        SELECT
            SPLIT_PART(description_fr, ',', 1) as produit,
            indication_code,
            gtin,
            description_fr,
            limitation_fr,
            fabricant,
            COALESCE(cashback_detected, FALSE) as is_cashback
        FROM sl_indications_periods
        WHERE valid_to IS NULL
        AND limitation_fr IS NOT NULL
        ORDER BY produit, indication_code
    """, conn)

    # Detecter les patterns de cash back pour affichage
    def detect_patterns(row):
        text = row['limitation_fr']
        fabricant = row['fabricant']
        if pd.isna(text):
            return []
        patterns_found = []
        for pattern, label in CASHBACK_PATTERNS:
            if re.search(pattern, text, re.IGNORECASE):
                patterns_found.append(label)
        # Verifier aussi si le fabricant apparait avec 'rembourse'
        if fabricant and not pd.isna(fabricant):
            fab_simple = fabricant.split()[0]
            if re.search(f'{fab_simple}.*rembourse', text, re.IGNORECASE):
                if 'Fabricant rembourse' not in patterns_found:
                    patterns_found.append('Fabricant rembourse')
        return patterns_found

    df['patterns'] = df.apply(detect_patterns, axis=1)

    return df


@st.cache_data(ttl=300)
def get_cashback_details():
    """Recupere les details complets du cashback avec phases LLM."""
    conn = get_connection()
    df = pd.read_sql("""
        SELECT
            id,
            SPLIT_PART(description_fr, ',', 1) as produit,
            indication_code,
            gtin,
            description_fr,
            limitation_fr,
            fabricant,
            cashback_labo,
            cashback_montant,
            cashback_excerpt,
            cashback_phases,
            cashback_text_extracted,
            cashback_phases_count
        FROM sl_indications_periods
        WHERE valid_to IS NULL
        AND cashback_detected = TRUE
        ORDER BY produit, indication_code
    """, conn)
    return df


def get_cashback_word_cloud(texts):
    """Extrait les mots distinctifs des limitations cash back."""
    stop_words = {
        'dans', 'pour', 'avec', 'les', 'des', 'une', 'par', 'que', 'qui', 'sur',
        'est', 'son', 'sont', 'aux', 'cette', 'ces', 'selon', 'sans', 'soit',
        'tout', 'tous', 'doit', 'etre', 'peut', 'plus', 'moins', 'faire', 'fait',
        'autre', 'autres', 'avoir', 'elle', 'elles', 'leur', 'leurs', 'mais',
        'donc', 'ainsi', 'lors', 'apres', 'avant', 'entre', 'sous', 'chez',
        'depuis', 'comme', 'contre', 'pendant', 'chaque', 'traitement', 'patients',
        'patient', 'mois', 'indication', 'medicament', 'therapie', 'etait', 'etre'
    }

    all_words = []
    for text in texts:
        if pd.isna(text):
            continue
        words = re.findall(r'[a-zA-Zéèêëàâäùûüôöîïç]+', text.lower())
        all_words.extend([w for w in words if len(w) > 3 and w not in stop_words])

    return Counter(all_words).most_common(40)


def main():
    # Header
    st.markdown('<p class="main-header">💊 SL Indications Browser</p>', unsafe_allow_html=True)
    st.markdown('<p class="sub-header">Navigateur des indications de la Liste des Specialites Suisse</p>', unsafe_allow_html=True)

    # Sidebar - Filtres et langue
    with st.sidebar:
        st.header("⚙️ Parametres")

        # Choix de la langue
        st.subheader("🌐 Langue")
        langue = st.radio(
            "Afficher les limitations en:",
            options=["Francais", "Deutsch", "Les deux"],
            index=0,
            horizontal=True
        )

        st.divider()

        # Filtres
        st.subheader("🔍 Filtres")

        # Recherche texte
        search_text = st.text_input("Rechercher", placeholder="Nom, code, GTIN...")

        # Filtre par fabricant
        fabricants = get_fabricants()
        selected_fabricant = st.selectbox(
            "Fabricant",
            options=["Tous"] + fabricants,
            index=0
        )

        # Filtre par statut (par defaut: actifs uniquement)
        status_filter = st.radio(
            "Statut",
            options=["Tous", "Actifs uniquement", "Expires uniquement"],
            index=1  # Actifs uniquement par defaut
        )

        # Filtre cashback
        cashback_filter = st.checkbox("💰 Cash Back uniquement", value=False,
                                      help="Afficher uniquement les produits avec remboursement du labo")

        # Filtre par periode
        st.subheader("📅 Periode")
        date_filter = st.checkbox("Filtrer par date")
        if date_filter:
            col1, col2 = st.columns(2)
            with col1:
                date_from = st.date_input("Du", value=datetime(2023, 1, 1))
            with col2:
                date_to = st.date_input("Au", value=datetime.now())

    # Charger les donnees
    try:
        df = load_data()
        stats = get_stats()
    except Exception as e:
        st.error(f"Erreur de connexion a la base de donnees: {e}")
        st.info("Assurez-vous que Supabase est en cours d'execution sur le port 54322")
        return

    # Metriques en haut
    col1, col2, col3, col4, col5 = st.columns(5)
    with col1:
        st.metric("📊 Total Periodes", f"{stats['total_periods']:,}")
    with col2:
        st.metric("✅ Actives", f"{stats['active_periods']:,}")
    with col3:
        st.metric("💊 Indications", f"{stats['unique_indications']:,}")
    with col4:
        st.metric("🏭 Fabricants", f"{stats['fabricants']:,}")
    with col5:
        st.metric("💰 Cash Back", f"{stats['cashback']:,}")

    st.divider()

    # Appliquer les filtres
    filtered_df = df.copy()

    if search_text:
        mask = (
            filtered_df['description_fr'].str.contains(search_text, case=False, na=False) |
            filtered_df['description_de'].str.contains(search_text, case=False, na=False) |
            filtered_df['indication_code'].str.contains(search_text, case=False, na=False) |
            filtered_df['dossier_ofsp'].str.contains(search_text, case=False, na=False) |
            filtered_df['gtin'].str.contains(search_text, case=False, na=False) |
            filtered_df['limitation_fr'].str.contains(search_text, case=False, na=False) |
            filtered_df['limitation_de'].str.contains(search_text, case=False, na=False)
        )
        filtered_df = filtered_df[mask]

    if selected_fabricant != "Tous":
        filtered_df = filtered_df[filtered_df['fabricant'] == selected_fabricant]

    if status_filter == "Actifs uniquement":
        filtered_df = filtered_df[filtered_df['valid_to'].isna()]
    elif status_filter == "Expires uniquement":
        filtered_df = filtered_df[filtered_df['valid_to'].notna()]

    if cashback_filter:
        filtered_df = filtered_df[filtered_df['cashback_detected'] == True]

    if date_filter:
        filtered_df = filtered_df[
            (filtered_df['valid_from'] >= pd.Timestamp(date_from)) &
            ((filtered_df['valid_to'].isna()) | (filtered_df['valid_to'] <= pd.Timestamp(date_to)))
        ]

    # Affichage
    st.subheader(f"📋 Resultats ({len(filtered_df)} periodes)")

    # Onglets pour vue liste ou detail
    tab1, tab2, tab3, tab4, tab5 = st.tabs(["📑 Vue Liste", "🔎 Vue Detail", "📦 Matrice Produits", "💰 Cash Back", "🌳 Graphe Decisionnel"])

    with tab1:
        # Preparer les colonnes selon la langue
        if langue == "Francais":
            display_cols = ['dossier_ofsp', 'indication_code', 'gtin', 'fabricant',
                          'description_fr', 'limitation_fr', 'valid_from', 'valid_to', 'cashback_detected']
            col_names = {
                'dossier_ofsp': 'Dossier OFSP',
                'indication_code': 'Code',
                'gtin': 'GTIN',
                'fabricant': 'Fabricant',
                'description_fr': 'Description',
                'limitation_fr': 'Limitation',
                'valid_from': 'Debut',
                'valid_to': 'Fin',
                'cashback_detected': '💰'
            }
        elif langue == "Deutsch":
            display_cols = ['dossier_ofsp', 'indication_code', 'gtin', 'fabricant',
                          'description_de', 'limitation_de', 'valid_from', 'valid_to', 'cashback_detected']
            col_names = {
                'dossier_ofsp': 'BAG-Dossier',
                'indication_code': 'Code',
                'gtin': 'GTIN',
                'fabricant': 'Hersteller',
                'description_de': 'Beschreibung',
                'limitation_de': 'Limitation',
                'valid_from': 'Von',
                'valid_to': 'Bis',
                'cashback_detected': '💰'
            }
        else:
            display_cols = ['dossier_ofsp', 'indication_code', 'gtin', 'fabricant',
                          'description_fr', 'limitation_fr', 'limitation_de', 'valid_from', 'valid_to', 'cashback_detected']
            col_names = {
                'dossier_ofsp': 'Dossier',
                'indication_code': 'Code',
                'gtin': 'GTIN',
                'fabricant': 'Fabricant',
                'description_fr': 'Description FR',
                'limitation_fr': 'Limitation FR',
                'limitation_de': 'Limitation DE',
                'valid_from': 'Debut',
                'valid_to': 'Fin',
                'cashback_detected': '💰'
            }

        display_df = filtered_df[display_cols].copy()
        # Convertir cashback en symbole
        display_df['cashback_detected'] = display_df['cashback_detected'].apply(lambda x: '💰' if x else '')
        display_df = display_df.rename(columns=col_names)

        st.dataframe(
            display_df,
            use_container_width=True,
            height=500,
            hide_index=True
        )

        # Export
        col1, col2 = st.columns([1, 4])
        with col1:
            csv = display_df.to_csv(index=False).encode('utf-8')
            st.download_button(
                "📥 Exporter CSV",
                csv,
                "sl_indications.csv",
                "text/csv",
                key='download-csv'
            )

    with tab2:
        # Vue detail avec cards
        if len(filtered_df) == 0:
            st.info("Aucun resultat trouve")
        else:
            # Pagination
            items_per_page = 10
            total_pages = (len(filtered_df) - 1) // items_per_page + 1

            col1, col2, col3 = st.columns([1, 2, 1])
            with col2:
                page = st.number_input("Page", min_value=1, max_value=total_pages, value=1)

            start_idx = (page - 1) * items_per_page
            end_idx = start_idx + items_per_page
            page_df = filtered_df.iloc[start_idx:end_idx]

            for _, row in page_df.iterrows():
                is_active = pd.isna(row['valid_to'])
                status_class = "active-badge" if is_active else "expired-badge"
                status_text = "✅ Actif" if is_active else "⏹️ Expire"

                with st.container():
                    # Header de la card
                    col1, col2, col3 = st.columns([2, 2, 1])
                    with col1:
                        st.markdown(f"### 💊 {row['indication_code']}")
                        st.caption(f"Dossier: {row['dossier_ofsp']} | GTIN: {row['gtin'] or 'N/A'}")
                    with col2:
                        st.markdown(f"**{row['fabricant'] or 'N/A'}**")
                    with col3:
                        st.markdown(f'<span class="period-badge {status_class}">{status_text}</span>',
                                  unsafe_allow_html=True)

                    # Periode
                    st.markdown(f"📅 **Periode:** {format_date(row['valid_from'])} → {format_date(row['valid_to'])}")

                    # Limitations selon la langue
                    if langue == "Francais" or langue == "Les deux":
                        st.markdown("**🇫🇷 Limitation (FR):**")
                        st.markdown(f'<div class="limitation-box">{row["limitation_fr"] or "N/A"}</div>',
                                  unsafe_allow_html=True)

                    if langue == "Deutsch" or langue == "Les deux":
                        st.markdown("**🇩🇪 Limitation (DE):**")
                        st.markdown(f'<div class="limitation-box limitation-box-de">{row["limitation_de"] or "N/A"}</div>',
                                  unsafe_allow_html=True)

                    st.divider()

            st.caption(f"Page {page}/{total_pages} - Total: {len(filtered_df)} resultats")

    with tab3:
        # Vue Matrice Produits
        st.markdown("### 📦 Matrice Produits / Indications / SKU")
        st.markdown("Vue hierarchique: **Produit** → **Indication** → **SKU** (les textes identiques sont fusionnes)")

        # Charger les donnees de la matrice
        matrix_df = get_product_matrix(active_only=(status_filter == "Actifs uniquement"))

        # Appliquer le filtre de recherche si present
        if search_text:
            matrix_df = matrix_df[
                matrix_df['produit'].str.contains(search_text, case=False, na=False) |
                matrix_df['indication_code'].str.contains(search_text, case=False, na=False) |
                matrix_df['limitation_fr'].str.contains(search_text, case=False, na=False)
            ]

        # Statistiques
        n_produits = matrix_df['produit'].nunique()
        n_indications = matrix_df['indication_code'].nunique()
        n_skus = matrix_df['gtin'].nunique()

        col1, col2, col3 = st.columns(3)
        with col1:
            st.metric("📦 Produits", n_produits)
        with col2:
            st.metric("📋 Indications", n_indications)
        with col3:
            st.metric("🏷️ SKUs", n_skus)

        st.divider()

        # Selecteur de produit
        produits = sorted(matrix_df['produit'].dropna().unique())
        selected_produit = st.selectbox(
            "Filtrer par produit:",
            options=["-- Tous les produits --"] + produits,
            key="produit_selector"
        )

        if selected_produit != "-- Tous les produits --":
            matrix_df = matrix_df[matrix_df['produit'] == selected_produit]

        # Grouper par produit
        for produit in matrix_df['produit'].unique():
            produit_df = matrix_df[matrix_df['produit'] == produit]
            n_indic = produit_df['indication_code'].nunique()
            fabricant = produit_df['fabricant'].iloc[0] if not produit_df['fabricant'].isna().all() else "N/A"

            with st.expander(f"📦 **{produit}** ({n_indic} indication{'s' if n_indic > 1 else ''}) - {fabricant}", expanded=(selected_produit != "-- Tous les produits --")):

                # Grouper par indication
                for indication in produit_df['indication_code'].unique():
                    indic_df = produit_df[produit_df['indication_code'] == indication]

                    # Grouper les SKUs par texte de limitation identique
                    limitation_groups = indic_df.groupby('limitation_fr', dropna=False).agg({
                        'gtin': list,
                        'description_fr': 'first'
                    }).reset_index()

                    st.markdown(f"##### 📋 Indication `{indication}`")

                    for _, lim_row in limitation_groups.iterrows():
                        gtins = lim_row['gtin']
                        limitation = lim_row['limitation_fr']
                        desc = lim_row['description_fr']

                        # Afficher les SKUs fusionnes
                        if len(gtins) > 1:
                            sku_text = f"🏷️ **{len(gtins)} SKUs:** " + ", ".join([str(g) for g in gtins[:5]])
                            if len(gtins) > 5:
                                sku_text += f" ... (+{len(gtins)-5} autres)"
                        else:
                            sku_text = f"🏷️ **SKU:** {gtins[0]}"

                        st.markdown(sku_text)
                        st.caption(f"_{desc}_" if desc else "")

                        # Afficher la limitation (une seule fois car fusionnee)
                        if limitation:
                            st.markdown(f'<div class="limitation-box">{limitation[:500]}{"..." if len(limitation) > 500 else ""}</div>',
                                      unsafe_allow_html=True)
                        else:
                            st.info("Pas de limitation")

                    st.markdown("---")

    with tab4:
        # Vue Cash Back detaillee
        st.markdown("### 💰 Regles de Cash Back")
        st.markdown("Liste complete des produits avec remboursement du laboratoire a l'assurance")

        # Charger les donnees detaillees
        cashback_df = get_cashback_details()

        # Statistiques
        n_cashback = len(cashback_df)
        n_produits = cashback_df['produit'].nunique()
        n_skus = cashback_df['gtin'].nunique()
        n_multi_phase = len(cashback_df[cashback_df['cashback_phases_count'] > 1])
        n_fabricants = cashback_df['fabricant'].nunique()

        col1, col2, col3, col4, col5 = st.columns(5)
        with col1:
            st.metric("💰 Indications", n_cashback)
        with col2:
            st.metric("📦 Produits", n_produits)
        with col3:
            st.metric("🏷️ SKUs", n_skus)
        with col4:
            st.metric("🔄 Multi-phases", n_multi_phase)
        with col5:
            st.metric("🏭 Fabricants", n_fabricants)

        st.divider()

        # Sous-onglets pour differentes vues
        cb_tab1, cb_tab2, cb_tab3 = st.tabs(["📋 Liste complete", "🔄 Multi-phases", "📊 Export"])

        with cb_tab1:
            # Filtres
            col1, col2, col3 = st.columns(3)
            with col1:
                fabricants_cb = ["Tous"] + sorted(cashback_df['fabricant'].dropna().unique().tolist())
                selected_fab = st.selectbox("Fabricant:", fabricants_cb, key="cashback_fab_detail")
            with col2:
                phase_filter = st.selectbox("Phases:", ["Toutes", "Mono-phase", "Multi-phases"], key="phase_filter")
            with col3:
                search_cb = st.text_input("Rechercher:", placeholder="Produit, indication...", key="search_cb")

            # Appliquer les filtres
            display_df = cashback_df.copy()
            if selected_fab != "Tous":
                display_df = display_df[display_df['fabricant'] == selected_fab]
            if phase_filter == "Mono-phase":
                display_df = display_df[display_df['cashback_phases_count'] <= 1]
            elif phase_filter == "Multi-phases":
                display_df = display_df[display_df['cashback_phases_count'] > 1]
            if search_cb:
                display_df = display_df[
                    display_df['produit'].str.contains(search_cb, case=False, na=False) |
                    display_df['indication_code'].str.contains(search_cb, case=False, na=False) |
                    display_df['fabricant'].str.contains(search_cb, case=False, na=False)
                ]

            st.markdown(f"**{len(display_df)} resultats**")
            st.divider()

            # Affichage par produit
            for produit in sorted(display_df['produit'].unique()):
                prod_df = display_df[display_df['produit'] == produit]
                fabricant = prod_df['fabricant'].iloc[0] if not prod_df['fabricant'].isna().all() else "N/A"
                n_indic = prod_df['indication_code'].nunique()
                has_multi = any(prod_df['cashback_phases_count'] > 1)
                phase_icon = "🔄" if has_multi else "1️⃣"

                with st.expander(f"{phase_icon} **{produit}** - {fabricant} ({n_indic} indication{'s' if n_indic > 1 else ''})"):
                    for _, row in prod_df.iterrows():
                        st.markdown(f"##### 📋 Indication `{row['indication_code']}`")

                        # Infos principales
                        col1, col2 = st.columns(2)
                        with col1:
                            if row['cashback_labo']:
                                st.markdown(f"**Labo:** {row['cashback_labo']}")
                            if row['cashback_montant']:
                                st.markdown(f"**Montant:** {row['cashback_montant']}")
                        with col2:
                            phases_count = row['cashback_phases_count'] or 0
                            st.markdown(f"**Phases:** {phases_count}")

                        # Afficher les phases si disponibles
                        if row['cashback_phases'] and phases_count > 0:
                            phases = row['cashback_phases']
                            if isinstance(phases, str):
                                phases = json.loads(phases)

                            st.markdown("**Details des phases:**")
                            for i, phase in enumerate(phases, 1):
                                phase_name = phase.get('phase_name', f'Phase {i}')
                                amount_type = phase.get('amount_type', 'N/A')
                                amount_value = phase.get('amount_value', 'Non specifie')
                                duration = phase.get('duration', '')
                                condition = phase.get('condition', '')

                                # Type de montant avec icone
                                type_icons = {
                                    'integral': '💯',
                                    'percentage': '📊',
                                    'fixed_amount': '💵',
                                    'per_unit': '📏',
                                    'defined_part': '📝',
                                    'forfait': '📦'
                                }
                                icon = type_icons.get(amount_type, '💰')

                                # Affichage structure avec markdown
                                st.markdown(f"**{icon} Phase {i}: {phase_name}**")
                                col_p1, col_p2 = st.columns(2)
                                with col_p1:
                                    st.caption(f"Type: {amount_type}")
                                    if duration:
                                        st.caption(f"Duree: {duration}")
                                with col_p2:
                                    st.markdown(f"**{amount_value or 'Communique separement'}**")
                                    if condition:
                                        st.caption(f"Condition: {condition}")

                        # Texte extrait
                        if row['cashback_text_extracted']:
                            with st.expander("📜 Texte cashback extrait"):
                                st.markdown(f"_{row['cashback_text_extracted']}_")

                        # Limitation complete
                        with st.expander("📄 Limitation complete"):
                            st.markdown(row['limitation_fr'] or "N/A")

                        st.markdown("---")

        with cb_tab2:
            # Vue specifique multi-phases
            st.markdown("#### 🔄 Produits avec plusieurs phases de remboursement")
            st.markdown("Ces produits ont des regles de cashback qui varient selon la phase du traitement")

            multi_df = cashback_df[cashback_df['cashback_phases_count'] > 1]

            if len(multi_df) == 0:
                st.info("Aucun produit multi-phases trouve")
            else:
                st.markdown(f"**{len(multi_df)} indications avec multi-phases**")
                st.divider()

                for _, row in multi_df.iterrows():
                    phases = row['cashback_phases']
                    if isinstance(phases, str):
                        phases = json.loads(phases)

                    with st.expander(f"🔄 **{row['produit']}** ({row['indication_code']}) - {row['fabricant']}"):
                        # Resume des phases
                        phases_summary = []
                        for i, phase in enumerate(phases, 1):
                            phase_name = phase.get('phase_name', f'Phase {i}')
                            amount_value = phase.get('amount_value') or phase.get('amount_type', 'N/A')
                            phases_summary.append(f"**{phase_name}**: {amount_value}")

                        st.markdown(" → ".join(phases_summary))

                        # Detail
                        for i, phase in enumerate(phases, 1):
                            col1, col2, col3 = st.columns(3)
                            with col1:
                                st.markdown(f"**Phase {i}:** {phase.get('phase_name', 'N/A')}")
                            with col2:
                                st.markdown(f"**Type:** {phase.get('amount_type', 'N/A')}")
                            with col3:
                                st.markdown(f"**Montant:** {phase.get('amount_value') or 'Non specifie'}")

                            if phase.get('duration'):
                                st.caption(f"Duree: {phase['duration']}")
                            if phase.get('condition'):
                                st.caption(f"Condition: {phase['condition']}")

                        # Texte original
                        if row['cashback_text_extracted']:
                            st.markdown("---")
                            st.markdown("**Texte original:**")
                            st.markdown(f"_{row['cashback_text_extracted']}_")

        with cb_tab3:
            # Export detaille
            st.markdown("#### 📊 Export des regles de cashback")

            # Preparer l'export
            export_data = []
            for _, row in cashback_df.iterrows():
                base_row = {
                    'produit': row['produit'],
                    'indication_code': row['indication_code'],
                    'gtin': row['gtin'],
                    'fabricant': row['fabricant'],
                    'cashback_labo': row['cashback_labo'],
                    'cashback_montant': row['cashback_montant'],
                    'phases_count': row['cashback_phases_count'] or 0,
                }

                # Ajouter les phases
                phases = row['cashback_phases']
                if phases:
                    if isinstance(phases, str):
                        phases = json.loads(phases)
                    for i, phase in enumerate(phases, 1):
                        base_row[f'phase_{i}_name'] = phase.get('phase_name', '')
                        base_row[f'phase_{i}_type'] = phase.get('amount_type', '')
                        base_row[f'phase_{i}_value'] = phase.get('amount_value', '')
                        base_row[f'phase_{i}_duration'] = phase.get('duration', '')
                        base_row[f'phase_{i}_condition'] = phase.get('condition', '')

                export_data.append(base_row)

            export_df = pd.DataFrame(export_data)

            # Afficher apercu
            st.markdown(f"**{len(export_df)} lignes a exporter**")
            st.dataframe(export_df.head(10), use_container_width=True, hide_index=True)

            # Boutons d'export
            col1, col2 = st.columns(2)
            with col1:
                csv = export_df.to_csv(index=False).encode('utf-8')
                st.download_button(
                    "📥 Exporter CSV",
                    csv,
                    "cashback_rules_detail.csv",
                    "text/csv",
                    key='download-cashback-detail-csv'
                )
            with col2:
                # Export JSON
                json_data = cashback_df.to_json(orient='records', force_ascii=False)
                st.download_button(
                    "📥 Exporter JSON",
                    json_data,
                    "cashback_rules.json",
                    "application/json",
                    key='download-cashback-json'
                )

    with tab5:
        # Vue Graphe Decisionnel
        st.markdown("### 🌳 Visualisation des arbres de decision")
        st.markdown("Selectionnez une indication pour voir son arbre de decision genere par IA.")

        # Selecteur d'indication
        unique_indications = get_unique_indications()

        # Creer un dictionnaire pour le selecteur
        indication_options = {
            f"{row['indication_code']} - {(row['description_fr'] or '')[:50]}...": row['indication_code']
            for _, row in unique_indications.iterrows()
        }

        selected_option = st.selectbox(
            "Choisir une indication:",
            options=["-- Selectionnez --"] + list(indication_options.keys()),
            key="graph_selector"
        )

        if selected_option != "-- Selectionnez --":
            selected_code = indication_options[selected_option]

            # Recuperer les infos de l'indication
            indication_row = unique_indications[unique_indications['indication_code'] == selected_code].iloc[0]
            limitation_text = indication_row['limitation_fr']

            # Afficher le texte de la limitation
            with st.expander("📜 Texte de la limitation", expanded=False):
                st.markdown(limitation_text)

            # Verifier si le graphe existe deja
            graph_data = get_decision_graph(selected_code)

            col1, col2 = st.columns([3, 1])

            if graph_data:
                with col2:
                    st.success("Graphe disponible")
                    st.caption(f"Modele: {graph_data.get('model_used', 'N/A')}")
                    if graph_data.get('generated_at'):
                        st.caption(f"Genere le: {graph_data['generated_at'].strftime('%d.%m.%Y')}")

                with col1:
                    st.markdown(f"**{graph_data.get('title', 'Sans titre')}**")
                    if graph_data.get('summary'):
                        st.markdown(f"_{graph_data['summary']}_")

                # Afficher le graphe Mermaid
                st.markdown("---")
                mermaid_code = graph_data.get('mermaid_code', '')

                if mermaid_code:
                    try:
                        st_mermaid(mermaid_code, height=500)
                    except Exception as e:
                        st.warning(f"Erreur d'affichage du graphe: {e}")
                        st.code(mermaid_code, language="mermaid")

                # Afficher les metadonnees
                if graph_data.get('metadata'):
                    with st.expander("📊 Metadonnees extraites"):
                        metadata = graph_data['metadata']
                        if isinstance(metadata, str):
                            metadata = json.loads(metadata)
                        if metadata.get('duree_traitement'):
                            st.markdown(f"**Duree de traitement:** {metadata['duree_traitement']}")
                        if metadata.get('remboursement'):
                            st.markdown(f"**Remboursement:** {metadata['remboursement']}")
                        if metadata.get('code_indication'):
                            st.markdown(f"**Code:** {metadata['code_indication']}")

                # Bouton pour regenerer
                if st.button("🔄 Regenerer le graphe", key="regen_graph"):
                    with st.spinner("Generation en cours via Claude Sonnet 4..."):
                        new_result = generate_graph_on_demand(selected_code, limitation_text)
                        if new_result:
                            st.success("Graphe regenere!")
                            st.rerun()
                        else:
                            st.error("Echec de la regeneration")

            else:
                with col2:
                    st.warning("Graphe non genere")

                # Verifier si l'API key est configuree
                has_api_key = bool(os.getenv("ANTHROPIC_API_KEY"))

                if not has_api_key:
                    st.error("⚠️ Variable ANTHROPIC_API_KEY non configuree")
                    st.info("Configurez-la pour generer des graphes: `set ANTHROPIC_API_KEY=votre_cle`")
                else:
                    if st.button("🚀 Generer le graphe", key="gen_graph", type="primary"):
                        with st.spinner("Generation en cours via Claude Sonnet 4... (peut prendre 10-30 secondes)"):
                            result = generate_graph_on_demand(selected_code, limitation_text)
                            if result:
                                st.success("Graphe genere avec succes!")
                                st.rerun()
                            else:
                                st.error("Echec de la generation. Verifiez votre cle API.")

        else:
            st.info("Selectionnez une indication dans la liste ci-dessus pour visualiser son arbre de decision.")

            # Afficher les stats des graphes
            conn = get_connection()
            cur = conn.cursor()
            cur.execute("SELECT COUNT(*) FROM sl_decision_graphs")
            total_graphs = cur.fetchone()[0]
            cur.execute("SELECT COUNT(DISTINCT indication_code) FROM sl_indications_periods WHERE limitation_fr IS NOT NULL")
            total_indications = cur.fetchone()[0]

            st.markdown(f"**Graphes generes:** {total_graphs}/{total_indications} indications")
            if total_indications > 0:
                progress = total_graphs / total_indications
                st.progress(progress, text=f"{progress*100:.1f}% de couverture")


if __name__ == "__main__":
    main()
