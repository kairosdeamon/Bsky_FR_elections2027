# Analyse de Graphe & Enrichissement

Le corpus collecté est transformé en **graphe de comptes et d’interactions**, enrichi d’un **sentiment par contenu**, puis diffusé par une API FastAPI et un frontend Plotly 3D explorable.

---

## 🕸️ Construction du Graphe

Code : `src/analysis/metrics.py` (`build_graph`, `community_metrics`, `stabilize_community_ids`, `layout_graph`).

- **Nœuds** : les comptes (`nodes.did`) ;
- **Arêtes** : `follow`, `reply`, `repost`, avec un **poids de 2** pour `reply` et `repost`, 1 pour `follow` ;
- **Communautés** : détection **Louvain** (`networkx`, `seed = 42`, pondérée par le poids des arêtes) ;
- **Positions 3D** : layout **spring** en dimension 3 (`seed = 42`) **uniquement sur le noyau d'interactions** (réponses/reposts) ; les nœuds reliés seulement par des follows sont placés de façon déterministe (offset sha256) à proximité de leurs cibles positionnées (M4) ; stocké dans `nodes.x/y/z`, avec **dispersion adaptative via le paramètre `k`** (`layout_k` : `k = max(1, (N/100)^(1/3)) / √N`, qui amplifie la répulsion sur les grands graphes pour limiter les amas) ; les coordonnées restent **normalisées** (pas de multiplication) et la **caméra du frontend est fixe** au chargement (F2). **Identifiants de communautés stables (M4)** : `stabilize_community_ids` réutilise l'identifiant précédent quand le coefficient de Jaccard avec l'ancienne communauté est ≥ 0,3 (`analyse_and_store` recharge la partition de `public.nodes`).

---

## 📊 Métriques de Communauté

| Métrique | Calcul | Nature |
| :--- | :--- | :--- |
| `degree`, `weighted_degree` | nombre d’interactions, pondérées | descriptif |
| `centrality` | centralité de degré NetworkX | descriptif |
| `pagerank` | PageRank NetworkX (robuste sur graphe non connexe) | sert de **taille des marqueurs** (fonction monotone normalisée), comme le PageRank dans [Gaumont et al. (2018)](https://journals.plos.org/plosone/article?id=10.1371/journal.pone.0201879) |
| `loyalty` (fidélité) | part d’interactions `reply`/`repost` **internes** à la communauté (`null` si aucune interaction) | **proxy** |
| `interference` (interférence) | part d’interactions `reply`/`repost` **externes** à la communauté (`null` si aucune interaction) | **proxy** |
| `internal_interactions`, `external_interactions` | compteurs bruts | descriptif |

Ces métriques ne mesurent que les interactions **collectées** sur la fenêtre ; elles sont des proxys de fidélisation et d’ouverture, pas des mesures de pouvoir ou d’influence causale.

---

## 😊 Sentiment : Lexique + Qualificateur LLM

Code : `src/analysis/sentiment.py` (`SentimentQualifier`), interface historique `src.analysis.sentiment.sentiment_fr`.

Le qualificateur est branché **derrière l’interface de sentiment existante** : chaque post ou commentaire non qualifié reçoit un `(score, label, source)`.

| Paramètre | Valeur / règle |
| :--- | :--- |
| `MISTRAL_API_KEY` | absente → **lexique** directement |
| `MISTRAL_MODEL` | `mistral-small-latest` par défaut |
| Appel LLM | `chat/completions`, température 0, `response_format = json_object` |
| Prompt | qualifier le sentiment d’un post public français de la présidentielle 2027, réponse JSON `{"score", "label"}` |
| Validation du payload | score dans `[-1, 1]`, label dans `{positive, negative, neutral}` ; tout écart → repli |
| **Repli automatique** | lexique français `sentiment_fr` en cas d’absence de clé, d’erreur HTTP/réseau ou de payload invalide |
| Cache | Redis, 24 h, par empreinte du texte |
| Traçabilité | `posts.sentiment_source` ∈ `{llm, lexicon}`, exposée par l’API |

Le **lexique** (`sentiment_fr`) compte les occurrences de mots positifs et négatifs français : `score = (pos − neg) / (pos + neg)`, label déduit du signe, `(0.0, neutral)` sans mot du lexique. Il gère la **négation** (un mot négation dans les 3 tokens précédents inverse la contribution : « Ce n'est pas bien » → négatif) et la **normalisation des pluriels** (« violences » → « violence »). Limites assumées : pas de lemmes ni d'analyse syntaxique complète.

---

## 💾 Rôles du Stockage

| Store | Contenu |
| :--- | :--- |
| PostgreSQL | `nodes` (comptes, communauté, positions, métriques JSONB, provenance seeds), `posts` (textes intégraux, sentiment, source), `edges` (liens, `occurred_at` = date de l'action), `collection_runs` (traçabilité), `sentiment_quality` (mesure de précision annotée) |
| Redis | cache des réponses API, cache des qualifiers LLM (clé incluant modèle et version de prompt) |
| Neo4j | **optionnel** (`NEO4J_ENABLED=1`) : refresh complet du graphe `(Account)` et des relations `INTERACT` à chaque analyse |

---

## 🖥️ API & Frontend

| Endpoint | Contenu |
| :--- | :--- |
| `GET /api/health` | état PostgreSQL, Redis, Neo4j |
| `GET /api/graph` | nœuds (communauté, position 3D, métriques), arêtes et **communautés nommées par leur seed principal** (`communities[].label`) |
| `GET /api/sankey` | flux **entre communautés** (réplies/reposts) centrés sur les communautés de candidats, **valeur = commentaires + reposts** (posts distincts en information secondaire), **étiquettes nommées par le seed principal**, **matrice communauté × communauté** (`matrix.labels`/`matrix.values`, lignes = origines, colonnes = réagissantes), filtre de période `from`/`to` (alias typés `date`, **422** si date invalide) |
| `GET /api/timeline` | **vraie série temporelle** : dates et, par communauté (nommée par son seed principal), volumes quotidiens de contenus avec détail `post`/`comment`/`repost` |
| `GET /api/indicators` | indicateurs agrégés **ventilés** (nœuds, seeds fiables, candidats déclarés couverts, communautés avec **taille + modularité**, contenus posts/commentaires, follows/réponses/reposts séparés), **sentiment par communauté avec effectif et méthode**, **dernière collecte** (date, fenêtre, seeds en échec, troncatures) |
| `GET /api/nodes/{did}` | fiche du compte, activité, sentiment agrégé, **posts et commentaires en texte intégral** avec score, label et source |

Frontend (`static/index.html`, Plotly 2.35.2 **servi localement**) : graphe 3D explorable (rotation, zoom), **clic sur un nœud** ouvrant le panneau de détail avec sentiment, influence et listes de contenus **et restreignant le graphe à son voisinage d'interactions** (F3). La **taille des marqueurs** est une fonction monotone du **PageRank** normalisé au graphe, et la **caméra est fixe** au chargement (`eye 1,5 / 1,5 / 1,2`, identique quel que soit le nombre de nœuds — F2) ; la lisibilité sur grands graphes repose sur la dispersion adaptative du layout (`k`) et la taille des marqueurs. **Lisibilité (F3)** : follows **masqués par défaut** avec bascule « Interactions uniquement », **recherche de compte** (handle ou nom, avec réinitialisation), **étiquettes des seeds** sur le graphe, **légende des communautés** dont les couleurs sont réparties régulièrement et les noms sont le **seed principal** de chaque communauté (`/api/graph`). La **moyenne de sentiment globale** de `/api/indicators` est **masquée** (`sentiment_avg = null`, statut `nonMesure`) tant qu’aucune précision n’a été mesurée sur un échantillon annoté (table `sentiment_quality`) ; la **couverture** des sources (`llm`/`lexicon`) est publiée à la place. **Onglet Timeline (F4)** : **vraie série temporelle** des contenus par communauté (`/api/timeline`, survol avec détail posts/commentaires/reposts), **Sankey des flux** avec sens indiqué (communauté d’origine → communauté qui réagit), valeur = commentaires + reposts, étiquettes nommées et **matrice communauté × communauté** en tableau HTML. **Onglet Indicateurs (F5)** : cartes ventilées (seeds fiables / total, candidats déclarés couverts, modularité Louvain stockée dans `collection_runs.modularity`, contenus posts/commentaires, follows/réponses/reposts séparés), composition des communautés (nom + taille), **sentiment par communauté avec effectif et méthode** (moyenne masquée tant que la précision n'est pas mesurée, comme la moyenne globale), et rappel de la **dernière collecte** (date, fenêtre, seeds en échec, troncatures). **Fiche nœud** : la méthode du sentiment affichée reflète la source réelle (`sentiment.sources` : LLM et/ou lexique FR), le **rang PageRank** avec effectif de base, des **définitions au survol** des métriques et l'**effectif de base** des proxys (interactions analysées). **Accessibilité et mobile (F6, vanilla JS/CSS)** : onglets avec rôles `tablist`/`tab` et `aria-selected` + navigation clavier (flèches), `aria-live` sur le statut santé et la sélection/recherche, `aria-label` sur la recherche et le graphe, **liste des comptes triable (`aria-sort`) et filtrée par la recherche existante** servant d'**alternative clavier au graphe** (ouverture de fiche au clavier), **palette Okabe-Ito** pour les communautés et les marqueurs imposteurs/non-officiels (plus de reliance à la seule couleur : noms en légende, liste et fiche), **mise en page en colonne unique sous 800 px** sans débordement horizontal, et **dates lisibles** (`formatDate` fr-FR) dans les fiches et la dernière collecte.
