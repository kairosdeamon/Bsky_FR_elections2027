# Bsky_FR_elections2027

![CI](https://github.com/kairosdeamon/Bsky_FR_elections2027/actions/workflows/ci.yml/badge.svg)

Prototype expérimental d’analyse de médias sociaux par communautés pour la présidentielle française 2027, à partir de données publiques Bluesky.

La méthodologie détaillée (principes, sources, collectes, analyse, qualité et limites) est documentée dans [docs/methodologie.md](docs/methodologie.md), sur le modèle de [CLAIR.vote Docs](https://docs.clair.vote/).

## DoD du test

- Application simple avec visualisation de graphe et communautés.
- Posts Bluesky récupérés sur une période de **14 jours**.
- Comptes seed : candidats, campagnes et partis, élargis aux comptes liés à l’activité « élection présidentielle ».
- Graphe explorable en **3D**, zoomable.
- Clic sur un nœud : infobulle avec personne / personne morale, informations générales, caucus politique / parti, sentiment analysis, analyse d’influence (posts, reposts, commentaires, fidélité à la communauté, interactions inter-communautés).
- Listes déroulantes des posts et commentaires en texte intégral.

## Architecture

- **Collecte** : API publique Bluesky (`getProfile`, `getAuthorFeed`, `getPostThread`, `getFollows`) pour la collecte par lots, et firehose **Jetstream** (`jetstream.py`) pour la collecte temps réel des posts des seeds (`wantedDids` + `wantedCollections`, reconnexion avec curseur `time_us`).
- **PostgreSQL** : nœuds, contenus, liens et métriques.
- **Redis** : cache des réponses API, file de qualification du sentiment et cache des qualifiers LLM (24 h).
- **Sentiment** : qualificateur LLM Mistral (`sentiment.py`) derrière l’interface existante. Sans `MISTRAL_API_KEY`, ou en cas d’échec API, repli automatique sur le lexique `analysis.sentiment_fr`. La source (`llm` ou `lexicon`) est stockée dans `posts.sentiment_source` et exposée par l’API. Modèle configurable via `MISTRAL_MODEL` (défaut `mistral-small-latest`).
- **Neo4j** : graphe des comptes et interactions.
- **Communautés** : Louvain via NetworkX, positions 3D par layout spring avec **écartement adaptatif au nombre de nœuds** (facteur `N^(1/3)`, caméra auto-ajustée) et **taille des marqueurs proportionnelle à la centralité eigenvector** — méthode inspirée de Gaumont et al. (2018, PLOS ONE).
- **Frontend** : Plotly 3D, clic sur un nœud, panneau latéral avec contenu intégral. Le **Graphe complet** n’affiche que les **profils de confiance** ; la vue **Untrusted profils** affiche le graphe complet avec les imposteurs/non-officiels marqués. Vue **Timeline** : Sankey des interactions **entre communautés** (centré sur les candidats présidentiels), valeurs cumulées posts/reposts/commentaires, **curseur de dates** et détail coloré au survol d’un flux ; vue **Indicateurs**.

## Installation locale

```bash
docker compose up -d
python3 -m venv .venv
. .venv/bin/activate
pip install -r requirements.txt
python collector.py --days 14
uvicorn app:app --host 127.0.0.1 --port 8000
```

Le cache de collecte est rattaché au **dernier run terminé** : une collecte est réutilisée depuis `collection_runs` uniquement si le run le plus récent est `completed` **et** a les mêmes paramètres **et** la même date de fenêtre (`today - days`, incluse dans `params_key`). Après une collecte avec d’autres paramètres ou un run en échec, la même commande relance une collecte complète au lieu d’afficher des statistiques obsolètes. `date` de fenêtre incluse : relancer le lendemain recharge les données. `--force` force toujours une recollecte.

Pour le qualificateur LLM, exporter `MISTRAL_API_KEY` avant la collecte (optionnel : sans clé, le lexique est utilisé).

Collecte temps réel Jetstream des posts des seeds, bornée dans le temps pour un test :

```bash
python jetstream.py --seconds 60
```

Ouvrir `http://127.0.0.1:8000`.

Les services sont publiés uniquement sur `127.0.0.1`. Les identifiants `local-dev-only` sont destinés au prototype local et doivent être changés avant tout usage non local.

## Tests

```bash
python -m pytest -q
```

Les tests unitaires couvrent le sentiment et les métriques de communauté. Les tests de smoke couvrent la santé des services et l’API avec les conteneurs démarrés.

Tests navigateur (frontend contre API mockée à fixtures, Chromium via Playwright) :

```bash
pip install -r tests/browser/requirements.txt
python -m playwright install chromium
BROWSER_TESTS=1 python -m pytest tests/browser -q
```

Ils couvrent le rendu du graphe, la rotation, le zoom, le survol et le clic sur un nœud, le filtrage des profils de confiance, la vue Untrusted profils, l’écartement des nœuds, le Sankey des volumes par communauté et le dashboard indicateurs. Ils sont ignorés par la CI classique. Limite connue : sous Chromium automatisé (SwiftShader), l’émission `plotly_click` ne se déclenche pas avec les événements CDP ; le test du clic émet donc l’événement Plotly pour valider le câblage clic → panneau, et le test de survol réel valide le picking 3D.

## CI

Le workflow [`.github/workflows/ci.yml`](.github/workflows/ci.yml) démarre PostgreSQL, Redis et Neo4j avec Docker Compose, attend leur disponibilité, installe les dépendances puis exécute `python -m pytest -q`. Il ne dépend pas de l’API Bluesky pour rester reproductible.

## Comptes seed et vérification

La liste est dans `seeds.json`. Les comptes standards sont des comptes officiels présumés ; les comptes **imposteurs** (label Bluesky `impersonation`) et **non officiels** (officieux, parodiques ou non identifiables) sont **conservés** avec `role = impersonator` ou `non_official` : ils sont marqués d’une forme de nœud distincte dans le graphe (croix rouge / losange orange), isolables via la vue **Impersonators** du frontend, et commentés dans [docs/methodologie.md](docs/methodologie.md).

**Vérification du 2026-12-31** (API publique `getProfile`) :

- **5 ajouts standards** : Manuel Bompard (`mbompard.bsky.social`, vérifié), Olivier Faure (`olivierfaure.bsky.social`, vérifié), François Bayrou (`bayrou.bsky.social`), Mouvement démocrate (`mouvementdemocrate.bsky.social`, vérifié), Philippe Poutou (`philippe-poutou.bsky.social`) ;
- **9 comptes marqués** : 2 `impersonator` (`manuelbompard`, `philippepoutou` — label Bluesky) et 7 `non_official` (`ep2027` officieux, `rnationaloff` « Compte non officiel », `lesrepublicains`, `horizons`, `brunoretailleau`, `renaissance` parodique, `npa` — profils vides ou non identifiables) ;
- **LinkedIn** renseigné pour 11 représentants (profils publics trouvés par recherche web) ; non trouvé pour Fabien Roussel et Nathalie Arthaud ;
- **Balayage des 29 candidats déclarés à la présidentielle 2027** (liste Wikipédia, 2026-12-31 ; LinkedIn inaccessible en lecture automatisée, découverte par recherche web + vérification `getProfile`) : 10 candidats ont un compte seed (les 8 initiaux + Éric Zemmour `eric-zemmour.bsky.social` et Dominique de Villepin `villepin.bsky.social`, compte miroir X, avec son groupe `avecvillepin.bsky.social`) ; un nouvel `impersonator` a été détecté (`ericzemmour.bsky.social`, label Bluesky) ; 19 candidats n’ont pas de compte Bluesky vérifiable (Asselineau, Becht, Dupont-Aignan, Durif, Kazib, Labib, Lalanne, Legrand, Le Pen, Lisnard, Markovic, Mathieu, Mikolajczak, Mlekuz, Philippe, Platret, Retailleau, Riner, Polony) ; handles trouvés mais profils vides ou homonymes non retenus.

La vérification réseau ne fait pas partie des tests CI ; `tests/test_seeds.py` contrôle la structure, l’unicité des handles, les marqueurs `impersonator`/`non_official` et le format des URLs LinkedIn.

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

## Prochaines itérations DoD (ordre convenu)

Le qualificateur LLM avec repli lexique (PR #4) et la collecte temps réel Jetstream (PR #5) sont livrés. Suite, dans l’ordre :

1. étendre et vérifier les seeds candidats/campagnes/partis (cette itération) ;
2. tests navigateur : zoom, rotation, clic sur un nœud + écartement, timeline, dashboard indicateurs ;
3. UI app : site, landing page graphe, page analyse « Politoscope », page méthode ;
4. fixtures de données pour des tests d’intégration sans appel externe ;
5. contrôles d’intégrité SQL `check-quality` inspirés de CLAIR.vote.

## Limites du prototype

- Sans `MISTRAL_API_KEY`, le sentiment repose sur un **lexique français simple** ; les appels LLM sont cachés 24 h dans Redis et retombent sur ce lexique en cas d’échec.
- La fidélité et l’interférence sont des **proxys** calculés sur les replies/reposts collectés.
- La collecte est bornée par `--max-pages`, `--max-threads` et `--max-replies` pour rester légère.
- Les données sont publiques et la période est relative à la date de collecte ;
- la couverture des seeds reste incomplète : **19 des 29 candidats déclarés** n’ont pas de compte Bluesky vérifiable (profils vides ou homonymes), listés dans [docs/qualite-et-limites.md](docs/qualite-et-limites.md#limites-assumées).

## Licence

Ce projet est publié sous **GNU AGPL v3** (voir [`LICENSE`](LICENSE)). Les dépendances tierces conservent leurs licences (Plotly.js : MIT, etc.).
