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
- **Audit 1 (Q2, Q4, Q5, Q6, Q7)** : migrations versionnées (`schema_migrations`) avec FK différées `NOT VALID` (`edges`/`posts` → `nodes`) et CHECK (`kind`, `status`, `sentiment_label`, `sentiment_score ∈ [-1,1]`) ; `edges.occurred_at` (date de l'action, repost = `reason.indexedAt`) utilisé par le filtre de dates du Sankey ; lexique avec **négation** (fenêtre de 3 tokens) et **pluriels**, cache LLM indexé **modèle + version de prompt**, prompt durci contre l'injection (`<post>` comme donnée), **moyenne globale masquée** jusqu'à mesure de précision sur échantillon annoté (`sentiment_quality`) avec couverture llm/lexicon publiée ; **PageRank** nommé ainsi, `loyalty`/`interference` à `null` sans interaction, follows **paginés** (10 pages max), `replies_received` en `count(*)` ; seeds enrichis de `candidature_declaree`, `source_url`, `verifie_le` (parti de Gabriel Attal corrigé : Renaissance) et filtre « candidats » du Sankey sur `candidature_declaree` ; documentation méthode/architecture mise à jour. **F2-F6 reportés au tour suivant.**
- **Audit 1 (check-quality bloquant + F1)** : nouvelle commande `python -m src.storage.quality` (exit 1 si un contrôle bloquant échoue) réunissant les contrôles de l'audit — 0 arête/post orphelin, 0 date future, 0 arête hors fenêtre, statut du dernier run, 100 % des seeds résolus ou échecs listés, delta de volume vs run précédent (`--max-delta-ratio`), cohérence `collection_runs`/tables, 0 contenu sans score, avec warning pour contents sans texte, dates hors fenêtre de posts et troncatures ; troncatures `pages`/`threads`/`replies`/`follows` **enregistrées** dans `collection_runs.truncations` ; **F1 vérifié sur le vrai serveur** : test d'intégration prouvant que le curseur `from`/`to` filtre réellement les flux du Sankey.
- **Audit 1 (F2)** : graphe minuscule au chargement corrigé — suppression de la caméra adaptative calculée sur les coordonnées brutes (`graphLayout` supprimé) : la **caméra reste fixe** (`eye 1,5/1,5/1,2`) au chargement et au changement de vue ; le layout spring utilise désormais un **paramètre `k` adaptatif** (`layout_k`) au lieu de multiplier les coordonnées (annulées par l'ajustement automatique des axes de Plotly) ; tests unitaire (`layout_k`, positions normalisées) et navigateur (caméra fixe) ajoutés.
- **Audit 1 (F3)** : lisibilité du graphe — **follows masqués par défaut** avec bascule « Interactions uniquement », **recherche de compte** (handle/nom + réinitialisation), **étiquettes des seeds** sur le graphe, **voisinage au clic** (le graphe se restreint aux interactions du nœud cliqué, panneau de détail conservé), **légende des communautés** avec couleurs réparties régulièrement (`hsl` selon le nombre de communautés) et **communautés nommées par leur seed principal** (nouveau champ `communities[].label` de `/api/graph`, repris dans la fiche nœud) ; 4 tests navigateur F3 + test d'intégration des étiquettes.
- **Audit 1 (F4)** : Sankey et Timeline rendables — **valeur des flux = commentaires + reposts** (posts distincts conservés en information secondaire), **étiquettes de communautés nommées par leur seed principal** (plus de « Communauté N »), **sens des flux indiqué** (origines → réagissantes), **matrice communauté × communauté** (`matrix` dans `/api/sankey` + tableau HTML), et **vraie série temporelle** dans l'onglet Timeline via le nouvel endpoint **`/api/timeline`** (volumes quotidiens posts/commentaires/reposts par communauté, survol détaillé) ; Tests : invariant `value = comments + reposts` en intégration, test `/api/timeline`, 2 tests navigateur F4.
- **Audit 1 (F5)** : pertinence des indicateurs — `/api/indicators` **ventilé** (seeds fiables / total, candidats déclarés couverts vs `seeds.json`, **modularité Louvain** calculée à l'analyse et stockée dans `collection_runs.modularity`, contenus posts/commentaires, follows/réponses/reposts séparés, composition des communautés nom + taille), **sentiment par communauté avec effectif et méthode** (moyenne masquée si précision non mesurée), **dernière collecte** rappelée (date, fenêtre, seeds en échec, troncatures) ; **fiche nœud** : méthode du sentiment basée sur la source réelle (`sentiment.sources`), **rang PageRank** avec effectif de base, **définitions au survol** des métriques et **effectif de base** des proxys ; Tests : test d'intégration `/api/indicators` étendu + source du sentiment, test navigateur F5.
- **Audit 1 (F6, vanilla JS/CSS — Mantine reporté à un tour ADR)** : accessibilité et mobile — **onglets `tablist`/`tab` avec `aria-selected` et navigation clavier (flèches)**, `aria-live` (santé, sélection/recherche), `aria-label` (recherche, graphe, panneau), **liste des comptes triable (`aria-sort`) et filtrée par la recherche** servant d'**alternative clavier au graphe** (ouverture de fiche au clavier), **palette Okabe-Ito** pour les communautés et les marqueurs imposteurs (vermillon) / non-officiels (pourpre), **mise en page en colonne unique sous 800 px** sans débordement horizontal (test viewport 390 px), et **dates lisibles** (`formatDate` fr-FR) dans les fiches et la dernière collecte ; 4 tests navigateur F6.
- **Audit final (B1, B2)** : B1 — une collecte `partial` ne détruit plus les seeds en échec : `carry_over_failed` recopie dans le staging l'identité, les posts et les arêtes (source **et** cible) des seeds en échec avant l'analyse, et le merge des nœuds est non destructif (`COALESCE` sur les champs descriptifs, `OR` sur `is_seed`/`candidature_declaree`, préservation de `raw` quand le staging ne contient qu'un stub) ; nouveau contrôle bloquant `failed_seeds_preserved`. B2 — `EXCLUDED_HANDLES` s'applique aussi aux tiers : résolution en DID en début de run (échec → publication annulée), variable `EXCLUDED_DIDS`, purge des nœuds/posts/arêtes du staging et du public, Jetstream ignore l'auteur exclu et ne crée pas d'arête vers une cible exclue ; nouveau contrôle bloquant `rgpd_exclusions` ; `docs/rgpd.md` et `.env.example` mis à jour (limite M1 Jetstream documentée). 6 tests d'intégration B1/B2.
