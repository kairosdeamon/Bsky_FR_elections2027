# Notice de traitement des données personnelles (RGPD)

> Document de prototype : il ne constitue pas un conseil juridique. **Une validation juridique est recommandée avant toute mise en ligne publique.**

## Finalité

Analyse de l’espace public Bluesky lié à l’élection présidentielle française 2027 : reconstruction de graphe d’interactions, détection de communautés, estimation de sentiment et de centralité.

## Données collectées

Uniquement des **données publiques** accessibles sans authentification via l’API publique Bluesky et le firehose Jetstream :

- profils publics (DID, handle, nom affiché, description) ;
- publications publiques et leurs interactions (réponses, reposts, follows) ;
- scores de sentiment **déduits** par un lexique ou un LLM (attribution automatique, pas une déclaration de l’opinion de la personne).

Aucune donnée privée, aucun message privé, aucune action authentifiée n’est collectée. Les comptes non publics ne sont pas pseudonymisés car ils ne sont pas collectés.

## Base légale et responsabilités

Les opinions politiques sont une catégorie particulière (article 9 RGPD). La base légale applicable (intérêt public, intérêt légitime, consentement le cas échéant) et le rôle de responsable/sous-traitant du traitement **doivent être confirmés par un juriste** avant publication.

## Durée de conservation

Prototype : le corpus est **reconstruit à chaque collecte** (`TRUNCATE` des tables) sur une fenêtre glissante (`--days`) ; les données plus anciennes que la fenêtre ne sont pas conservées. En production, une durée de conservation devra être définie et documentée.

## Droits des personnes

Chaque personne concernée peut exercer ses droits d’**accès, rectification, effacement, limitation, opposition et portabilité** en contactant les mainteneurs via [SECURITY.md](../SECURITY.md) ou une issue GitHub. Une procédure de retrait d’un compte du corpus sera documentée avant publication.

## Sécurité et partage

Les services sont liés à `127.0.0.1` par défaut. Avant tout partage public des données collectées, faire une analyse d’anonymisation/pseudonymisation et une validation juridique.
