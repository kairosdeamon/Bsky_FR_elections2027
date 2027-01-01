# Qualité, Contrôles & Limites

La qualité repose sur trois niveaux : des **tests automatisés** qui ne dépendent d’aucun service externe, des **garde-fous** intégrés aux pipelines, et des **limites assumées** documentées pour ne pas sur-interpréter les résultats.

---

## ✅ Tests & CI

```bash
python -m pytest -q
```

| Niveau | Couverture | Dépendances |
| :--- | :--- | :--- |
| Tests unitaires | graphe et métriques (`test_analysis.py`), qualificateur sentiment mocké (`test_sentiment.py`), conversion des messages Jetstream et stockage mocké (`test_jetstream.py`) | aucun réseau, aucun service |
| Tests de smoke | santé des services et API `/api/health`, `/api/graph` avec TestClient (`test_smoke.py`) | PostgreSQL, Redis, Neo4j réels |
| CI (GitHub Actions, runner hébergé `ubuntu-latest`) | services Docker Compose, dépendances verrouillées (`requirements-lock.txt`), tests unitaires + intégration réelle + tests navigateur Playwright | Docker Compose et Chromium fournis par le runner GitHub |
| Tests navigateur (`tests/browser`, lancés avec `BROWSER_TESTS=1`) | frontend contre API mockée à fixtures : rotation, zoom, survol, clic, profils de confiance, vue Untrusted profils, écartement des nœuds, Sankey inter-communautés (hover et curseur de dates), dashboard indicateurs | Chromium via Playwright + `tests/browser/requirements.txt` ; ignorés en CI classique |

Limite des tests navigateur automatisés : sous Chromium/CDP (SwiftShader), l’émission `plotly_click` ne se produit pas avec les événements souris automatisés, bien que le picking 3D fonctionne (hover réel validé). Le test du clic émet donc l’événement Plotly pour vérifier le câblage clic → panneau ; la validation du clic réel reste à faire manuellement dans un navigateur.

La CI ne dépend **ni de l’API Bluesky ni de l’API Mistral** : les appels externes sont mockés, pour des exécutions reproductibles.

---

## 🛡️ Garde-Fous en Place

| Garde-fou | Effet |
| :--- | :--- |
| Retries avec backoff (3 tentatives, délai doublé) | une erreur transitoire API n’interrompt pas la collecte |
| Bornages (`--days`, `--max-pages`, `--max-threads`, `--max-replies`, `--seconds`) | collecte bornée, rejouable à coût connu |
| Échec de seed journalisé, non bloquant | un seed en échec n’arrête pas le passage |
| Validation stricte du JSON du LLM (score ∈ [-1, 1], label connu) | un payload inattendu déclenche le repli, pas une donnée aberrante |
| Repli lexique sans clé ou en cas d’échec LLM | le sentiment est toujours produit |
| Cache Redis (API, LLM) | moins d’appels externes, coûts et latences bornés |
| Upserts sur identifiants sources (DID, URI) | ré-exécutions idempotentes, pas de doublons |
| `collection_runs` | chaque passage est traçable (statut `running`/`completed`/`partial`/`failed`, volumes, erreur, `failed_seeds`) ; la collecte utilise un schéma de staging puis une bascule courte pour ne pas bloquer l’API |
| Cache de collecte par paramètres (`params_key` + date de fenêtre + empreinte du code d’analyse) | réutilisation uniquement si le **dernier run** est `completed` avec la même clé ; les runs `partial`/`failed` ne sont pas réutilisés ; `--force` force une recollecte sans cache API |
| Licence | GNU AGPL v3 (`LICENSE`) ; les dépendances tierces conservent leurs licences |
| `posts.sentiment_source` | la part de sentiment produit par LLM est auditable |
| Services sur `127.0.0.1`, identifiants `local-dev-only` | aucune exposition publique par défaut |

---

## ⚠️ Limites Assumées

- Le **sentiment LLM** est une annotation descriptive du ton, non validée contre des labels humains à ce stade ; sans clé API, il repose sur un **lexique français simple** ;
- la **fidélité** et l’**interférence** sont des **proxys** calculés sur les replies/reposts collectés, bornés par les paramètres de collecte ;
- la collecte par lots **reconstruit le corpus** à chaque passage sur une fenêtre relative à la date de collecte ;
- la collecte temps réel ne couvre que les **posts nouveaux des seeds** (pas leurs follows ni leurs reposts) ;
- il n’existe pas encore de **contrôles d’intégrité SQL automatisés** (invariants et seuils du type `check-quality`) : les volumes et la cohérence sont vérifiés par les tests et la lecture des runs, pas par des invariants de base — c’est une piste d’itération ;
- les données sont **publiques** et la période est relative : les résultats décrivent la collecte, pas l’opinion générale ;
- le filtre de période du Sankey utilise la date du contenu lié à l’arête : pour les **reposts**, il s’agit de la date du post d’origine (approximation, la date du repost n’étant pas stockée) ;
- **couverture des seeds incomplète** : sur les 29 candidats déclarés à la présidentielle 2027 (liste Wikipédia, 2026-12-31), **19 n’ont pas de compte Bluesky vérifiable** — Asselineau, Becht, Dupont-Aignan, Durif, Kazib, Labib, Lalanne, Legrand, **Le Pen**, Lisnard, Markovic, Mathieu, Mikolajczak, Mlekuz, **Philippe**, Platret, **Retailleau**, Riner, Polony. Les handles trouvés étaient des **profils vides ou des homonymes** et n’ont pas été retenus ; la carte du graphe sous-représente donc ces personnalités.

---

## 📚 Références Méthodologiques

- **Lignée Politoscope / ISC-PIF** : analyse de réseau des élections françaises (2017, 2022) et qualification sémantique de corpus par **phylomémies** (Gargantext), sans LLM — voir [Achitouv & Chavalarias (2025), *Frontiers in Political Science*](https://www.frontiersin.org/journals/political-science/articles/10.3389/fpos.2025.1653101/full) et les [débats de 2022](https://politoscope.org/2022/03/les-debats-de-2022/) ;
- **Annotation zero-shot par LLM** : Gilardi et al. (2023), *ChatGPT as a text annotator?* ; Ziems et al. (2024), *Large language models are zero-shot political text classifiers* ;
- **Validité et reproductibilité des annotations LLM** : Carlson et al. (2026), *Strategic Management Journal* ;
- **Validation rigoureuse future** (labels LLM + labels humains avec intervalles de confiance) : Angelopoulos et al. (2023), [Prediction-Powered Inference](https://arxiv.org/abs/2305.04127) ;
- **Méthodologie d’ingestion open data** : [CLAIR.vote Docs](https://docs.clair.vote/) (sources, orchestrateur, qualité) ; le projet [OpenPortability](https://github.com/ISCPIF/OpenPortability), archivé au profit de GPS.social, a inspiré la traçabilité des collections et les retries.
