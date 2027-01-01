# Notice de traitement des données personnelles (RGPD)

> Document de prototype : il ne constitue pas un conseil juridique. **Une validation juridique est recommandée avant toute mise en ligne publique.**

## Finalité

Analyse de l’espace public Bluesky lié à l’élection présidentielle française 2027 : reconstruction de graphe d’interactions, détection de communautés, estimation de sentiment et de centralité.

## Données collectées

Uniquement des **données publiques** accessibles sans authentification via l’API publique Bluesky et le firehose Jetstream :

- profils publics (DID, handle, nom affiché, description) ;
- publications publiques et leurs interactions (réponses, reposts, follows) ;
- scores de sentiment **déduits** par un lexique ou un LLM (attribution automatique, pas une déclaration de l’opinion de la personne).

Aucune donnée privée, aucun message privé, aucune action authentifiée n’est collecté. Les comptes non publics ne sont pas collectés.

**Envoi à un sous-traitant :** lorsque `MISTRAL_API_KEY` est configurée, le **texte des publications est envoyé à l’API Mistral** pour la qualification du sentiment. Sans clé, le lexique local `sentiment.py` est utilisé. Les appels LLM sont mis en cache **24 h** dans Redis.

## Base légale et responsabilités

Les opinions politiques sont une catégorie particulière (article 9 RGPD). La base légale applicable (intérêt public, intérêt légitime, consentement le cas échéant) et le rôle de responsable/sous-traitant du traitement **doivent être confirmés par un juriste** avant publication.

## Durées de conservation

- Corpus PostgreSQL : reconstruction par lots sur une **fenêtre glissante** (`--days`, défaut 14 jours) ; la publication par lots préserve les contenus réécrits par Jetstream depuis le début du lot.
- Collecte temps réel Jetstream : les contenus ajoutés entre deux collectes par lots sont conservés jusqu’à la prochaine reconstruction.
- Cache Redis des réponses API : **300 s** ; cache LLM : **24 h**.

## Droits des personnes

Chaque personne concernée peut exercer ses droits d’**accès, rectification, effacement, limitation, opposition et portabilité** via le **canal privé** de [SECURITY.md](../SECURITY.md) (security advisory), **pas via une issue publique**.

**Procédure de retrait :** les mainteneurs ajoutent le handle du compte à la variable d’environnement `EXCLUDED_HANDLES` (liste séparée par des virgules) ; le compte est alors exclu de la collecte par lots et de Jetstream à la prochaine exécution.

## Sécurité et partage

Les services sont liés à `127.0.0.1` par défaut. Avant tout partage public des données collectées, faire une analyse d’anonymisation/pseudonymisation et une validation juridique.
