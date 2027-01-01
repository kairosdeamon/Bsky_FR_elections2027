# Sources de Données & Pipelines de Collecte

Toutes les données viennent de **sources publiques Bluesky**. Deux pipelines les ingèrent : une **collecte par lots** (`src/collect/collector.py`) qui rebuild le corpus sur une fenêtre glissante, et une **collecte temps réel** (`src/collect/jetstream.py`) qui consomme le firehose Jetstream pour les posts des seeds. Chaque écriture est un upsert idempotent sur l’identifiant source (DID pour les comptes, URI `at://` pour les contenus).

---

## 🌐 Sources Suivies

| Source | Ressource | Ce qui est ingéré |
| :--- | :--- | :--- |
| API publique Bluesky (`public.api.bsky.app/xrpc/`) | `app.bsky.actor.getProfile` | Profils des seeds et des comptes suivis (DID, handle, nom, description) |
| API publique Bluesky | `app.bsky.graph.getFollows` | Comptes suivis par chaque seed (liens `follow`) |
| API publique Bluesky | `app.bsky.feed.getAuthorFeed` | Posts, reposts et commentaires des seeds sur la fenêtre `--days` |
| API publique Bluesky | `app.bsky.feed.getPostThread` | Réponses aux posts originaux des seeds (profondeur 1) |
| Jetstream (`wss://jetstream2.bsky.app/subscribe`) | flux temps réel, filtres `wantedDids` + `wantedCollections=app.bsky.feed.post` | Posts et commentaires **nouveaux** des seeds, au fil de l’eau |
| `seeds.json` (versionné) | liste curatée à la main | Comptes seeds : candidats, campagnes, partis, avec `entity_type`, `party`, `role`, **`candidature_declaree`, `source_url`, `verifie_le`** (provenance) |

Les comptes sans compte Bluesky officiel vérifiable, et ceux portant un label d’imposture ou explicitement marqués non officiels, sont **conservés** dans `seeds.json` avec `role = impersonator` ou `non_official` : ils sont marqués d’une forme de nœud distincte dans le graphe et isolables via la vue **Untrusted profils**. La liste documente les choix de curation ; elle peut être adaptée sans modifier le pipeline.

---

## 📦 Collecte par Lots — `src/collect/collector.py`

Commande : `python -m src.collect.collector --days 14`. Le déroulé d’un passage :

1. **Initialisation** : migrations PostgreSQL via la commande dédiée `python -m src.storage.db` (verrou consultatif) ; ping Redis et Neo4j (`init_db`, sans DDL ; Neo4j uniquement si `NEO4J_ENABLED=1`) ; prise du verrou consultatif `pg_try_advisory_lock` avant tout DDL (un seul écrivain à la fois) ; ouverture d’un run `collection_runs` (`started_at`, `days`, `status = running`) ;
2. **Staging** : création d’un schéma `staging_<run_id>` avec des tables `LIKE public.*` et `search_path` pointé dessus — les tables publiques ne sont pas verrouillées pendant les appels réseau ;
3. **Pour chaque seed**, dans l’ordre de `seeds.json`, dans une **savepoint** (`conn.transaction()`) : un échec annule seulement ce seed et est journalisé (`failed_seeds`) ;
   - résolution du profil (`getProfile`) et upsert du nœud ;
   - lecture **paginée des follows** (100 par page, 10 pages maximum, troncature journalisée dans les stats) et création des liens `follow` ;
   - parcours paginé de l’`author feed` (curseur), jusqu’à `--max-pages` pages ou jusqu’à la borne `--days` ; upsert des posts, arêtes `repost` et `reply`, compteurs `posts` / `reposts` / `comments` (les caractères NUL sont assainis) ;
   - pour `--max-threads` posts originaux, lecture du thread (profondeur 1) et upsert de `--max-replies` réponses maximum, avec upsert des auteurs ;
4. **Qualification du sentiment** de tous les posts sans score (`process_sentiment_queue`, parcours direct des lignes sans file Redis, voir [Analyse & enrichissement](analyse-et-enrichissement.md)) ;
5. **Analyse du graphe** : communautés, métriques, positions 3D, écriture PostgreSQL (staging) ; publication Neo4j optionnelle (`NEO4J_ENABLED=1`) après commit PostgreSQL, en best-effort ;
6. **Bascule courte** : suppression des lignes de lot obsolètes et fusion du staging dans les tables publiques **sans écraser les lignes réécrites par Jetstream depuis le début du lot** (`updated_at`), puis `DROP SCHEMA`, dans une transaction brève ;
7. **Clôture du run** : si le nombre de seeds réussis est inférieur au seuil `--min-seed-ratio` (défaut `0,9`), la publication est **annulée** : le staging est annulé, le corpus existant est préservé et le run est marqué `failed`. Sinon, `collection_runs` passe à `completed`, ou à **`partial`** si des seeds ont échoué (avec `failed_seeds`), ou à `failed` avec l’erreur. Seuls les runs `completed` sont réutilisables par le cache.

---

## 📡 Collecte Temps Réel — `src/collect/jetstream.py`

Commande : `python -m src.collect.jetstream --seconds 60`. Le déroulé :

1. **Résolution des seeds** : chaque handle de `seeds.json` est résolue en DID via `getProfile` (les échecs sont journalisés) ; les profils sont upsertés comme dans la collecte par lots ;
2. **Subscription Jetstream** avec `wantedCollections=app.bsky.feed.post` et un paramètre `wantedDids` par seed : le filtrage est fait **côté serveur**, le flux ne transporte que les contenus utiles ;
3. **Pour chaque message** `kind = commit` : conversion en post (`at://{repo}/app.bsky.feed.post/{rkey}`, `indexedAt` déduit de `time_us`), upsert pour `create`/`update`, **suppression** du post et de ses arêtes pour `delete`, arête `reply` si le record porte un parent, handle résolu depuis la table `nodes` ; les caractères NUL sont assainis ;
4. **Reprise sur coupure** : en cas d’erreur WebSocket ou réseau, reconnexion avec le **curseur `time_us`** du dernier message lu, **persisté dans la table `jetstream_state`** et relu au démarrage — aucun post lu n’est perdu, aucun n’est compté deux fois (upsert) ;
5. **Commits par lots** : les écritures sont commitées par paquets (tous les 100 posts **ou toutes les 5 secondes**, à chaque reconnexion et en fin de flux) pour rendre les données visibles et limiter la perte en cas de crash ;
6. **Clôture** : à l’échéance `--seconds`, qualification du sentiment et analyse du graphe (PostgreSQL + Neo4j) puis clôture du run `completed`, ou `partial` si des seeds ont échoué ; en cas d’interruption (`KeyboardInterrupt`) ou d’erreur, le run est marqué `failed` avec le type et le message de l’erreur.

---

## 🔁 Retries, Cache et Bornages

| Mécanisme | Comportement |
| :--- | :--- |
| Retries API Bluesky | 3 tentatives, timeout 30 s, backoff `2^attempt` secondes (1 s puis 2 s) |
| Cache Redis des réponses API | clé par endpoint + paramètres, TTL 300 s par défaut |
| Cache Redis des sentiments LLM | clé `sentiment:llm:<sha256(text)>`, TTL 24 h |
| Bornes de collecte (lots) | `--days` (14), `--max-pages` (10), `--max-threads` (20), `--max-replies` (50) |
| Borne de collecte (temps réel) | `--seconds` (60) |

La clé de réutilisation de collecte (`params_key`) inclut les paramètres, la date de fenêtre, l’empreinte du code (`collector.py`, `metrics.py`, `sentiment.py`), le mode et le modèle de sentiment, et n’est réutilisable que pendant **24 h**. Les handles listés dans `EXCLUDED_HANDLES` sont exclus des collectes par lots et de Jetstream.

---

## 🕒 Traçabilité — `collection_runs`

| Colonne | Rôle |
| :--- | :--- |
| `started_at`, `finished_at` | bornes du passage |
| `days` | fenêtre demandée (lots) ; `NULL` pour le temps réel |
| `status` | `running`, `completed` ou `failed` |
| `seeds`, `nodes`, `edges`, `contents`, `posts`, `reposts`, `comments` | volumes constatés |
| `error` | message d’erreur en cas d’échec |
| `failed_seeds` | seeds en échec (run `partial`) |

La table `jetstream_state` persiste le curseur `time_us` de la collecte temps réel.

Voir le détail des tables dans le schéma de `src/storage/db.py`.
