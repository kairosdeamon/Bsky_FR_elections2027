# Méthodologie — Bsky_FR_elections2027

**Bsky_FR_elections2027** est un prototype expérimental d’analyse de médias sociaux par communautés pour la présidentielle française 2027, à partir de **données publiques Bluesky**. Il explore, à petite échelle et en lecture seule, le croisement de deux approches : l’**annotation de contenus par LLM** (sentiment des posts et commentaires) et l’**analyse de graphes de communautés** héritée des travaux du Politoscope / ISC-PIF. La documentation de cette méthodologie suit le modèle de [CLAIR.vote Docs](https://docs.clair.vote/) : principes explicites, inventaires en tableaux, déroulés des pipelines et limites assumées.

---

## 🎯 Vision & Principes Déontologiques

### 1. Données Publiques, Lecture Seule
- Seules les données **publiques** de Bluesky sont collectées (posts, replies, reposts, follows, profils) ;
- aucune action authentifiée, aucun message privé, aucun compte utilisateur ;
- les services locaux sont publiés uniquement sur `127.0.0.1`, avec des identifiants `local-dev-only` à changer avant tout usage non local.

### 2. Neutralité et Descriptivité
- Aucun commentaire partisan ou jugement politique n’est produit ;
- le sentiment est une **mesure descriptive** du ton d’un contenu, pas une qualification de ses auteurs ; sa source (`llm` ou `lexicon`) est stockée et exposée ;
- les métriques d’influence (fidélité, interférence) sont des **proxys** calculés sur les interactions collectées, pas des mesures de pouvoir.

### 3. Traçabilité des Données
- Chaque compte conserve son **DID** et chaque contenu son **URI** Bluesky (`at://…`), de quoi remonter à l’original ;
- chaque collecte est tracée dans `collection_runs` (période, statut, volumes, erreur) ;
- chaque sentiment porte sa **source** (`posts.sentiment_source`) ;
- la curation des comptes seeds est documentée dans `seeds.json`.

### 4. Sobriété et Reproductibilité
- Les collectes sont **bornées** (`--days`, `--max-pages`, `--max-threads`, `--max-replies`, `--seconds`) pour rester légères ;
- les appels sont mis en **cache** (Redis) et retentés avec **backoff** ;
- la CI ne dépend ni de l’API Bluesky ni de l’API Mistral : les tests externes sont mockés.

---

## 🏗️ Architecture Globale

```mermaid
flowchart TD
  subgraph Sources["Sources publiques Bluesky"]
    API["API publique XRPC<br/>getProfile, getAuthorFeed,<br/>getPostThread, getFollows"]
    JET["Jetstream<br/>firehose temps réel"]
  end
  subgraph Collecte["Pipelines de collecte"]
    BATCH["src/collect/collector.py<br/>collecte par lots"]
    RT["src/collect/jetstream.py<br/>collecte temps réel"]
  end
  subgraph Stockage["Stockage centralisé"]
    PG[("PostgreSQL<br/>nodes, posts, edges,<br/>collection_runs<br/>FK + CHECK, migrations versionnées")]
    RD[("Redis<br/>cache API,<br/>cache LLM 24 h<br/>(clé versionnée)")]
    N4[("Neo4j (optionnel)<br/>NEO4J_ENABLED=1<br/>profil Docker graph")]
  end
  subgraph Analyse["Analyse & enrichissement"]
    SENT["Sentiment<br/>LLM Mistral + repli lexique"]
    COMM["Communautés<br/>Louvain + métriques + layout 3D"]
  end
  subgraph Diffusion["Diffusion"]
    FASTAPI["API FastAPI<br/>127.0.0.1:8000"]
    WEB["Frontend Plotly 3D<br/>clic sur un nœud"]
  end
  API -->|lots| BATCH
  JET -->|temps réel| RT
  BATCH -->|upsert| PG
  RT -->|upsert| PG
  BATCH -->|cache| RD
  PG --> SENT
  SENT -->|score, label, source| PG
  PG --> COMM
  COMM -->|communauté, métriques, x/y/z| PG
  PG -->|refresh complet| N4
  PG --> FASTAPI
  FASTAPI --> WEB
```

**Contrats et garanties en place :**

- chaque collecte par lots écrit dans un **schéma de staging dédié au run**, puis fusionne en une transaction courte (`updated_at` pour préserver les écritures Jetstream) ; un **verrou advisory** PostgreSQL sérialise collectes et Jetstream ;
- **migrations versionnées** (`schema_migrations`, `python -m src.storage.db`) : clés étrangères `edges → nodes` et `posts → nodes` (**différées, `NOT VALID`** pour tolérer l'existant) et contraintes `CHECK` sur `kind`, `status`, `sentiment_label` et `sentiment_score ∈ [-1, 1]` ;
- `edges.occurred_at` porte la **date de l'action** (repost : `reason.indexedAt`), utilisée par le filtre de dates du Sankey — un repost récent d'un contenu ancien ne déforme plus la timeline ;
- métriques : **PageRank** nommé ainsi (robuste sur graphe non connexe), `loyalty`/`interference` à `null` sans interaction, follows **paginés** (100 par page, 10 pages max) ;
- seeds : champs de **provenance** `candidature_declaree`, `source_url`, `verifie_le` dans `seeds.json` et `nodes` ; le filtre « candidats » du Sankey s'appuie sur `candidature_declaree`, pas sur `role` ;
- sentiment : lexique avec **négation** (fenêtre de 3 tokens) et **normalisation des pluriels** ; cache LLM indexé par **modèle + version de prompt** ; le texte du post est encapsulé comme **donnée** (`<post>…</post>`) pour parer à l'injection de prompt ; la **moyenne globale est masquée** dans `/api/indicators` tant qu'aucune mesure de précision sur échantillon annoté n'existe (table `sentiment_quality`), la **couverture** llm/lexicon est publiée.

---

## 🚩 Carte « impersonators » (imposteurs & comptes non officiels)

Les comptes portant un label Bluesky `impersonation` ou se déclarant non officiels ne sont **pas exclus** : ils sont conservés dans `seeds.json` avec `role = impersonator` ou `non_official`, afin de **documenter les usurpations plutôt que de les masquer**.

- **Encodage visuel** : croix vermillon (`#D55E00`) = `impersonator` (label Bluesky), losange pourpre (`#CC79A7`) = `non_official` (compte officieux, parodique ou non identifiable) — palette **Okabe-Ito** adaptée au daltonisme (F6). Plotly 3D ne supportant pas de tétraèdre natif, la croix et le losange sont les formes distinctes retenues ;
- **Vue dédiée** : le bouton **Untrusted profils** de l’en-tête du frontend (`/`) affiche le graphe complet avec ces nœuds marqués (croix/losange) ; le **Graphe complet** n’affiche que les profils de confiance. Un lien vers la présente page est disponible dans le même en-tête, et chaque fiche nœud porte un badge d’alerte ;
- **LinkedIn** : les profils professionnels publics des représentants seeds sont linked depuis la fiche nœud lorsqu’ils ont été trouvés (recherche web du 2026-12-31, 11 comptes) ; non trouvés pour Fabien Roussel et Nathalie Arthaud. Ces liens sont des sources de recoupement, pas une vérification d’identité ;
- **Méthodologie ISC-PIF** : OpenPortability (dépôt archivé, devenu GPS.social sur GitLab IN2P3) ne documente pas de traitement spécifique des impostures dans son code archivé ; le marquage s’appuie sur les **labels Bluesky** et sur les principes de **traçabilité** de CLAIR.vote.

---

## 📑 Sommaire de la Méthodologie

| Page | Contenu |
| :--- | :--- |
| [Sources & collectes](sources-et-collectes.md) | API Bluesky, Jetstream, curation des seeds, déroulés des pipelines, retries, bornages, `collection_runs` |
| [Analyse & enrichissement](analyse-et-enrichissement.md) | Graphe, communautés Louvain, métriques, sentiment lexique + LLM, stockage, API et frontend |
| [Qualité, contrôles & limites](qualite-et-limites.md) | Tests et CI, garde-fous en place, limites assumées, références méthodologiques |
