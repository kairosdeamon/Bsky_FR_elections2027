# Bsky_FR_elections2027

![CI](https://github.com/kairosdeamon/Bsky_FR_elections2027/actions/workflows/ci.yml/badge.svg)

Prototype expérimental d’analyse de médias sociaux par communautés pour la présidentielle française 2027, à partir de données publiques Bluesky.

La méthodologie détaillée (principes, sources, collectes, analyse, qualité et limites) est documentée dans [docs/methodologie.md](docs/methodologie.md), sur le modèle de [CLAIR.vote Docs](https://docs.clair.vote/).

## Architecture

- **Organisation** : code en paquet `src/` — `collect/` (collecte par lots et Jetstream), `analysis/` (métriques, sentiment, rendu graphique), `storage/` (accès PostgreSQL/Redis/Neo4j), `api/` (FastAPI). Commandes : `python -m src.collect.collector`, `python -m src.collect.jetstream`, `python -m uvicorn src.api.app:app`.
- **Collecte** : API publique Bluesky (`getProfile`, `getAuthorFeed`, `getPostThread`, `getFollows`) pour la collecte par lots, et firehose **Jetstream** (`src/collect/jetstream.py`) pour la collecte temps réel des posts des seeds (`wantedDids` + `wantedCollections`, reconnexion avec curseur `time_us`).
- **PostgreSQL** : nœuds, contenus, liens et métriques.
- **Redis** : cache des réponses API, file de qualification du sentiment et cache des qualifiers LLM (24 h).
- **Sentiment** : qualificateur LLM Mistral (`src/analysis/sentiment.py`) derrière l’interface existante. Sans `MISTRAL_API_KEY`, ou en cas d’échec API, repli automatique sur le lexique `src.analysis.sentiment.sentiment_fr`. La source (`llm` ou `lexicon`) est stockée dans `posts.sentiment_source` et exposée par l’API. Modèle configurable via `MISTRAL_MODEL` (défaut `mistral-small-latest`).
- **Neo4j (optionnel, désactivé par défaut)** : graphe des comptes et interactions. Pour l’activer : `docker compose --profile graph up -d` et exporter `NEO4J_ENABLED=1` (sinon `NEO4J_ENABLED=0`, aucune dépendance à Neo4j).
- **Communautés** : Louvain via NetworkX, positions 3D par layout spring avec **dispersion adaptative via le paramètre `k`** (limite les amas sur grands graphes, coordonnées normalisées) et **caméra fixe** au chargement, **taille des marqueurs proportionnelle au PageRank** — méthode inspirée de Gaumont et al. (2018, PLOS ONE).
- **Frontend** : Plotly 3D, clic sur un nœud, panneau latéral avec contenu intégral. Le **Graphe complet** n’affiche que les **profils de confiance** ; la vue **Untrusted profils** affiche le graphe complet avec les imposteurs/non-officiels marqués. Vue **Timeline** : Sankey des interactions **entre communautés** (centré sur les candidats présidentiels), valeurs cumulées posts/reposts/commentaires, **curseur de dates** et détail coloré au survol d’un flux ; vue **Indicateurs**.

## Installation locale

```bash
docker compose up -d
python3 -m venv .venv
. .venv/bin/activate
pip install -r requirements-lock.txt
python -m src.storage.db
python -m src.collect.collector --days 14
python -m src.storage.quality
python -m uvicorn src.api.app:app --host 127.0.0.1 --port 8000
```

Le cache de collecte est rattaché au **dernier run terminé** : une collecte est réutilisée depuis `collection_runs` uniquement si le run le plus récent est `completed` **et** a les mêmes paramètres **et** la même date de fenêtre (`today - days`, incluse dans `params_key`, avec une empreinte du code d’analyse). Après une collecte avec d’autres paramètres ou un run en échec/`partial`, la même commande relance une collecte complète au lieu d’afficher des statistiques obsolètes. `--force` force toujours une recollecte (sans cache API).

La collecte écrit dans un **schéma de staging** puis bascule les tables publiques en **transaction courte** : l’API reste disponible pendant la collecte. Un seed en échec est journalisé sans interrompre le passage ; si des seeds ont échoué, le run est marqué **`partial`** (avec la liste `failed_seeds`) et n’est **pas** réutilisable par le cache. La publication est **annulée** si le nombre de seeds réussis est inférieur au seuil (`--min-seed-ratio`, défaut `0,9`) : le corpus existant est préservé et le run est marqué `failed`.

Pour le qualificateur LLM, exporter `MISTRAL_API_KEY` avant la collecte (optionnel : sans clé, le lexique est utilisé). Voir [.env.example](.env.example) pour les variables d’environnement.

Collecte temps réel Jetstream des posts des seeds, bornée dans le temps pour un test :

```bash
python -m src.collect.jetstream --seconds 60
```

Ouvrir `http://127.0.0.1:8000`.

Les services sont publiés uniquement sur `127.0.0.1`. Les identifiants `local-dev-only` sont destinés au prototype local et doivent être changés avant tout usage non local.

## Tests

```bash
python -m pytest -q
```

Les tests unitaires couvrent le sentiment et les métriques de communauté. Les tests de smoke couvrent la santé des services et l’API avec les conteneurs démarrés.

Les tests d’intégration (`tests/test_integration.py`) utilisent une **base de test dédiée** (`politoscope_test`) et ne s’exécutent que si `INTEGRATION=1` est défini ; sans cette variable, ils sont ignorés et n’écrivent rien dans la base configurée.

Tests navigateur (frontend contre API mockée à fixtures, Chromium via Playwright) :

```bash
pip install -r tests/browser/requirements.txt
python -m playwright install chromium
BROWSER_TESTS=1 python -m pytest tests/browser -q
```

Ils couvrent le rendu du graphe, la rotation, le zoom, le survol et le clic sur un nœud, le filtrage des profils de confiance, la vue Untrusted profils, l’écartement des nœuds, le Sankey inter-communautés avec curseur de dates et dashboard indicateurs. Ils sont aussi exécutés par la CI. Limite connue : sous Chromium automatisé (SwiftShader), l’émission `plotly_click` ne se déclenche pas avec les événements CDP ; le test du clic émet donc l’événement Plotly pour valider le câblage clic → panneau, et le test de survol réel valide le picking 3D.

## CI

Le workflow [`.github/workflows/ci.yml`](.github/workflows/ci.yml) s’exécute sur un **runner GitHub hébergé** (`ubuntu-latest`), avec les actions **épinglées par SHA**. Il démarre PostgreSQL, Redis et Neo4j avec Docker Compose, attend leur disponibilité, installe les dépendances puis exécute `python -m pytest -q`, et arrête les services en `always()`. Il ne dépend pas de l’API Bluesky pour rester reproductible.

## Comptes seed et vérification

La liste est dans `seeds.json`. Les comptes standards sont des comptes officiels présumés ; les comptes **imposteurs** (label Bluesky `impersonation`) et **non officiels** (officieux, parodiques ou non identifiables) sont **conservés** avec `role = impersonator` ou `non_official` : ils sont marqués d’une forme de nœud distincte dans le graphe (croix rouge / losange orange), isolables via la vue **Untrusted profils** du frontend, et commentés dans [docs/methodologie.md](docs/methodologie.md).

**Vérification du 2026-12-31** (API publique `getProfile`) :

- **5 ajouts standards** : Manuel Bompard (`mbompard.bsky.social`, vérifié), Olivier Faure (`olivierfaure.bsky.social`, vérifié), François Bayrou (`bayrou.bsky.social`), Mouvement démocrate (`mouvementdemocrate.bsky.social`, vérifié), Philippe Poutou (`philippe-poutou.bsky.social`) ;
- **9 comptes marqués** : 2 `impersonator` (`manuelbompard`, `philippepoutou` — label Bluesky) et 7 `non_official` (`ep2027` officieux, `rnationaloff` « Compte non officiel », `lesrepublicains`, `horizons`, `brunoretailleau`, `renaissance` parodique, `npa` — profils vides ou non identifiables) ;
- **LinkedIn** renseigné pour 11 représentants (profils publics trouvés par recherche web) ; non trouvé pour Fabien Roussel et Nathalie Arthaud ;
- **Balayage des candidats déclarés à la présidentielle 2027** (liste Wikipédia, 2026-12-31 ; découverte par recherche web + vérification `getProfile`) : `seeds.json` contient **35 comptes**, dont **15 labellisés `candidat`** (comptes de candidats, campagnes et miroirs — le labeling sera affiné, voir [docs/qualite-et-limites.md](docs/qualite-et-limites.md)) ; un `impersonator` a été détecté (`ericzemmour.bsky.social`, label Bluesky) ; les candidats sans compte Bluesky vérifiable (profils vides ou homonymes non retenus) sont listés dans [docs/qualite-et-limites.md](docs/qualite-et-limites.md#limites-assumées).

La vérification réseau ne fait pas partie des tests CI ; `tests/test_seeds.py` contrôle la structure, l’unicité des handles, les marqueurs `impersonator`/`non_official` et le format des URLs LinkedIn.

## Image de vérification

`docs/graph-test.png` présente une collecte réelle de test. Les seeds sont numérotés et listés avec leur communauté.

Régénérer l’image :

```bash
python -m src.analysis.render_graph
```

## Limites du prototype

- Sans `MISTRAL_API_KEY`, le sentiment repose sur un **lexique français simple** ; les appels LLM sont cachés 24 h dans Redis et retombent sur ce lexique en cas d’échec.
- La fidélité et l’interférence sont des **proxys** calculés sur les replies/reposts collectés.
- La collecte est bornée par `--max-pages`, `--max-threads` et `--max-replies` pour rester légère.
- Les données sont publiques et la période est relative à la date de collecte ;
- la couverture des seeds reste incomplète : plusieurs candidats déclarés n’ont pas de compte Bluesky vérifiable (profils vides ou homonymes), listés dans [docs/qualite-et-limites.md](docs/qualite-et-limites.md#limites-assumées).

## Contribution, sécurité et données personnelles

- Contribution : [CONTRIBUTING.md](CONTRIBUTING.md)
- Sécurité : [SECURITY.md](SECURITY.md) · Code de conduite : [CODE_OF_CONDUCT.md](CODE_OF_CONDUCT.md)
- Données personnelles : [notice de traitement RGPD](docs/rgpd.md)
- Historique des itérations et notes DoD : [CHANGELOG.md](CHANGELOG.md)

## Licence

Ce projet est publié sous **GNU AGPL v3** (voir [`LICENSE`](LICENSE)). Les dépendances tierces conservent leurs licences, notamment **Plotly.js (MIT)**, **NetworkX (BSD-3-Clause)**, **FastAPI (MIT)**, **psycopg (LGPL-3.0)** et **Neo4j Community (GPL-3.0)**.
