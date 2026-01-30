-- Schema pour les donnees Spezialitaetenliste (SL)
-- Base de donnees: PostgreSQL (Supabase)

-- Table des snapshots (metadonnees d'import)
CREATE TABLE IF NOT EXISTS sl_snapshots (
    id SERIAL PRIMARY KEY,
    year INTEGER NOT NULL,
    month INTEGER NOT NULL,
    source_file VARCHAR(255) NOT NULL,
    imported_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
    UNIQUE(year, month, source_file)
);

-- Table des indications FR/DE fusionnees avec GTIN
CREATE TABLE IF NOT EXISTS sl_indications (
    id SERIAL PRIMARY KEY,
    snapshot_id INTEGER REFERENCES sl_snapshots(id) ON DELETE CASCADE,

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

    -- Donnees brutes
    raw_data_fr JSONB,
    raw_data_de JSONB,

    created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP
);

-- Index pour ameliorer les performances
CREATE INDEX IF NOT EXISTS idx_indications_snapshot ON sl_indications(snapshot_id);
CREATE INDEX IF NOT EXISTS idx_indications_dossier ON sl_indications(dossier_ofsp);
CREATE INDEX IF NOT EXISTS idx_indications_code ON sl_indications(indication_code);
CREATE INDEX IF NOT EXISTS idx_indications_gtin ON sl_indications(gtin);
CREATE INDEX IF NOT EXISTS idx_snapshots_year_month ON sl_snapshots(year, month);
