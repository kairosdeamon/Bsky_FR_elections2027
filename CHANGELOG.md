# Changelog — notes d’itération

Historique des objectifs DoD et raffinements, déplacé du README pour en faire un guide utilisateur.

## DoD du test

- Application simple avec visualisation de graphe et communautés.
- Posts Bluesky récupérés sur une période de **14 jours**.
- Comptes seed : candidats, campagnes et partis, élargis aux comptes liés à l’activité « élection présidentielle ».
- Graphe explorable en **3D**, zoomable.
- Clic sur un nœud : infobulle avec personne / personne morale, informations générales, caucus politique / parti, sentiment analysis, analyse d’influence (posts, reposts, commentaires, fidélité à la communauté, interactions inter-communautés).
- Listes déroulantes des posts et commentaires en texte intégral.

## Affinements DoD — OpenPortability

Le dépôt [ISCPIF/OpenPortability](https://github.com/ISCPIF/OpenPortability) est archivé ; le projet continue sous le nom **GPS.social** sur GitLab IN2P3. Les raffinements retenus pour ce prototype sont limités à :

- traçabilité des collections via la table `collection_runs` (période, statut, seeds, nœuds, interactions, contenus) ;
- retries API avec backoff pour la collecte Bluesky ;
- collecte limitée aux données publiques, sans actions authentifiées ni messages privés ;
- conservation des proxys explicitement documentés pour le sentiment et l’influence.

## Prochaines itérations DoD (ordre convenu, historique)

Le qualificateur LLM avec repli lexique (PR #4) et la collecte temps réel Jetstream (PR #5) sont livrés. Ordre initial :

1. étendre et vérifier les seeds candidats/campagnes/partis ;
2. tests navigateur : zoom, rotation, clic sur un nœud + écartement, timeline, dashboard indicateurs ;
3. UI app : site, landing page graphe, page analyse « Politoscope », page méthode ;
4. fixtures de données pour des tests d’intégration sans appel externe ;
5. contrôles d’intégrité SQL `check-quality` inspirés de CLAIR.vote.

## Journal des pull requests

- **PR #4** : qualificateur LLM Mistral avec repli lexique.
- **PR #5** : collecte temps réel Jetstream.
- **PR #6** : extension et vérification des seeds.
- **PR #7** : itération DoD 2 — endpoints timeline/indicateurs, frontend et tests navigateur Playwright.
- **PR #8** : cache de collecte par paramètres, vue Untrusted profils, Sankey inter-communautés avec curseur de dates, layout adaptatif et centralité eigenvector.
- **PR #9** : phase 1 de l’audit externe (bloquants F1/S1/Q1/R1/R2 + structure/partage public) puis **phase 2 system design** — collecte en staging avec bascule courte (API non bloquée), savepoint par seed + assainissement NUL, statut `partial` avec `failed_seeds`, version d’analyse dans la clé de cache, health 503 générique, gzip, lifespan, Jetstream par lots avec curseur persisté et delete/update, tests d’intégration sur services réels, Playwright en CI, dépendances verrouillées. S5 (Neo4j/Redis) reporté pour arbitrage ultérieur.
- **Audit 2 (C1, bloquant)** : seuil minimal de seeds réussis avant publication (`--min-seed-ratio`, défaut `0,9`) ; une panne totale annule la publication, préserve le corpus existant et marque le run `failed`.
- **Audit 2 (C5-C11)** : Jetstream commits temporels (100 posts ou 5 s), finalisation protégée, publication Neo4j après commit PostgreSQL en best-effort, file Redis du sentiment supprimée (parcours direct), reset du sentiment si le texte change, clé de cache complète (code + mode/modèle + validité 24 h), threads en échec → `partial`, statistiques fusionnées après savepoint, publication par lots préservant les écritures Jetstream (`updated_at`), tests d’intégration sur **base de test dédiée** avec gate `INTEGRATION=1`, notice RGPD complétée (Mistral, durées, contact privé, `EXCLUDED_HANDLES`).
- **Audit 2 (objective iii)** : approche hybride Neo4j/Redis — Redis conservé pour les caches, **Neo4j optionnel et désactivé par défaut** (`NEO4J_ENABLED=0`, profil Docker `graph`, health `disabled`, publication best-effort après commit PostgreSQL) ; la CI active le profil avec `NEO4J_ENABLED=1`.
