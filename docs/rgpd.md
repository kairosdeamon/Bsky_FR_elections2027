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

- Corpus PostgreSQL : reconstruction par lots sur une **fenêtre glissante** (`--days`, défaut 14 jours) ; la publication par lots fusionne sans effacer les lignes réécrites depuis le début du lot (`updated_at`).
- Collecte temps réel Jetstream : les posts marqués `origin = 'jetstream'` et encore dans la fenêtre sont reportés dans le staging à chaque collecte par lots, avec leurs arêtes et nœuds (correctif M1 de l'audit final). Limite résiduelle documentée : un post supprimé sur Bluesky pendant que Jetstream était arrêté peut survivre jusqu'à la fin de la fenêtre, et le JSON `raw` d'un post peut citer un compte exclu via un embed.
- Cache Redis des réponses API : **300 s** ; cache LLM : **24 h**.

## Droits des personnes

Chaque personne concernée peut exercer ses droits d’**accès, rectification, effacement, limitation, opposition et portabilité** via le **canal privé** de [SECURITY.md](../SECURITY.md) (security advisory), **pas via une issue publique**.

**Procédure de retrait (effective depuis l'audit final B2) :** les mainteneurs ajoutent le handle du compte à `EXCLUDED_HANDLES` et/ou son DID à `EXCLUDED_DIDS` (listes séparées par des virgules).

- En début de chaque collecte par lots, les handles exclus sont **résolus en DID** ; si un handle exclu est **irrésolvable, la publication est annulée** (corpus existant préservé).
- Les **nœuds, posts et arêtes** des comptes exclus sont **purgés du staging et des tables publiques** pendant la publication (arêtes source, cible ou `ref_uri` pointant vers un DID exclu).
- **Jetstream** ignore les messages de ces comptes et ne crée **aucune arête vers une cible exclue**.
- Le contrôle bloquant **`rgpd_exclusions`** de `check-quality` (`python -m src.storage.quality`) vérifie qu'**aucune ligne** ne subsiste pour un compte exclu (par handle ou par DID).
- Le JSON `raw` d'un autre post peut encore **citer** un compte exclu (embed) : cette citation est conservée et documentée ici ; elle ne constitue pas une collecte du compte exclu.

## Sécurité et partage

Les services sont liés à `127.0.0.1` par défaut. Avant tout partage public des données collectées, faire une analyse d’anonymisation/pseudonymisation et une validation juridique.
