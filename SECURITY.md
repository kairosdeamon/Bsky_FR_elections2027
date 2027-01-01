# Security Policy

## Versions supportées

Seule la branche `main` est supportée pour les correctifs de sécurité.

## Signaler une vulnérabilité

Ne signalez **pas** de vulnérabilité de sécurité via une issue GitHub publique. Utilisez plutôt :

- l’option **« Report a vulnerability »** (security advisory privé) sur la page du dépôt GitHub, ou
- contactez les mainteneurs via les coordonnées publiques du dépôt.

Merci d’inclure les étapes de reproduction et l’impact estimé. Nous accuserons réception et communiquerons sur la correction avant publication.

## Points d’attention du prototype

- Les identifiants `local-dev-only` de `docker-compose.yml` et [.env.example](.env.example) sont **uniquement pour le développement local** : ne les réutilisez pas en production.
- Les services sont liés à `127.0.0.1` ; ne les exposez pas publiquement sans durcissement (authentification, réseau restreint).
- Le projet collecte des **données publiques** Bluesky ; voir la [notice RGPD](docs/rgpd.md) avant toute mise en ligne.
- Les actions GitHub de la CI sont épinglées par SHA pour limiter les risques de supply chain.
