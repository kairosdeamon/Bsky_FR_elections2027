# Bsky_FR_elections2027

![CI](https://github.com/kairosdeamon/Bsky_FR_elections2027/actions/workflows/ci.yml/badge.svg)

Prototype expérimental d’analyse de médias sociaux par communautés pour la présidentielle française 2027, à partir de données publiques Bluesky.

## DoD du test

- Application simple avec visualisation de graphe et communautés.
- Posts Bluesky récupérés sur une période de **14 jours**.
- Comptes seed : candidats, campagnes et partis, élargis aux comptes liés à l’activité « élection présidentielle ».
- Graphe explorable en **3D**, zoomable.
- Clic sur un nœud : infobulle avec personne / personne morale, informations générales, caucus politique / parti, sentiment analysis, analyse d’influence (posts, reposts, commentaires, fidélité à la communauté, interactions inter-communautés).
- Listes déroulantes des posts et commentaires en texte intégral.

## Architecture

- **Collecte** : API publique Bluesky (`getProfile`, `getAuthorFeed`, `getPostThread`, `getFollows`). Le firehose Jetstream a été testé, mais n’est pas utilisé dans cette version pour rester léger.
- **PostgreSQL** : nœuds, contenus, liens et métriques.
- **Redis** : cache des réponses API et file de qualification du sentiment.
- **Neo4j** : graphe des comptes et interactions.
- **Communautés** : Louvain via NetworkX, positions 3D par layout spring.
- **Frontend** : Plotly 3D, clic sur un nœud, panneau latéral avec contenu intégral.

## Installation locale

```bash
docker compose up -d
python3 -m venv .venv
. .venv/bin/activate
pip install -r requirements.txt
python collector.py --days 14
uvicorn app:app --host 127.0.0.1 --port 8000
```

Ouvrir `http://127.0.0.1:8000`.

Les services sont publiés uniquement sur `127.0.0.1`. Les identifiants `local-dev-only` sont destinés au prototype local et doivent être changés avant tout usage non local.

## Tests

```bash
python -m pytest -q
```

Les tests unitaires couvrent le sentiment et les métriques de communauté. Les tests de smoke couvrent la santé des services et l’API avec les conteneurs démarrés.

## CI

Le workflow [`.github/workflows/ci.yml`](.github/workflows/ci.yml) démarre PostgreSQL, Redis et Neo4j avec Docker Compose, attend leur disponibilité, installe les dépendances puis exécute `python -m pytest -q`. Il ne dépend pas de l’API Bluesky pour rester reproductible.

## Comptes seed et vérification

La liste est dans `seeds.json`. Les comptes sans compte Bluesky officiel vérifiable ont été exclus, ainsi que les comptes portant des labels d’imposture ou explicitement marqués non officiels. La liste documente les choix de curation ; elle peut être adaptée sans modifier le pipeline.

## Image de vérification

`docs/graph-test.png` présente la collecte réelle de test : 18 seeds, 1 099 nœuds, 1 527 interactions et 429 contenus. Les seeds sont numérotés et listés avec leur communauté.

Régénérer l’image :

```bash
python render_graph.py
```

## Affinements DoD — OpenPortability

Le dépôt [ISCPIF/OpenPortability](https://github.com/ISCPIF/OpenPortability) est archivé ; le projet continue sous le nom **GPS.social** sur GitLab IN2P3. Les raffinements retenus pour ce prototype sont limités à :

- traçabilité des collections via la table `collection_runs` (période, statut, seeds, nœuds, interactions, contenus) ;
- retries API avec backoff pour la collecte Bluesky ;
- collecte limitée aux données publiques, sans actions authentifiées ni messages privés ;
- conservation des proxys explicitement documentés pour le sentiment et l’influence.

## Base pour l’itération 1

Cette version sert de socle pour la première itération :

- brancher un qualificateur LLM derrière l’interface de sentiment existante ;
- ajouter la collecte temps réel via Jetstream ;
- étendre et vérifier la liste des seeds candidats/campagnes/partis ;
- ajouter des tests navigateur pour le zoom, la rotation et le clic sur un nœud ;
- ajouter des fixtures de données pour des tests d’intégration sans appel externe.

## Limites du prototype

- Le sentiment est un **lexique français simple**, pas un LLM.
- La fidélité et l’interférence sont des **proxys** calculés sur les replies/reposts collectés.
- La collecte est bornée par `--max-pages`, `--max-threads` et `--max-replies` pour rester légère.
- Les données sont publiques et la période est relative à la date de collecte.
