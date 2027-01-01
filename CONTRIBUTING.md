# Contribuer à Bsky_FR_elections2027

Merci de contribuer ! Ce projet est un prototype expérimental d’analyse de réseaux sociaux Bluesky ; les contributions sont bienvenues, dans le respect du [code de conduite](CODE_OF_CONDUCT.md).

## Prérequis

- Python 3.12+, Docker et Docker Compose ;
- un compte GitHub pour les pull requests.

## Installation de développement

```bash
git clone https://github.com/kairosdeamon/Bsky_FR_elections2027.git
cd Bsky_FR_elections2027
docker compose up -d
python3 -m venv .venv
. .venv/bin/activate
pip install -r requirements-lock.txt
python -m src.storage.db
```

Copier [.env.example](.env.example) si vous souhaitez configurer les variables d’environnement. Ne committez jamais de secrets (`.env`, clés API).

## Workflow de contribution

1. **Ne poussez jamais directement sur `main`** : créez une branche de tâche `vibe/<slug>-<suffix>` depuis `main`.
2. Faites des changements **ciblés**, en suivant le style existant (modules Python à la racine, documentation dans `docs/`).
3. Exécutez les tests avant de pousser :

   ```bash
   python -m pytest -q
   pip install -r tests/browser/requirements.txt
   python -m playwright install chromium
   BROWSER_TESTS=1 python -m pytest tests/browser -q
   ```

4. Poussez la branche et ouvrez une **pull request en draft** avec un résumé et la vérification effectuée.
5. La CI (runner GitHub hébergé) doit passer avant la revue et le merge.

## Types de contributions bienvenues

- corrections de bugs et tests ;
- améliorations de la documentation (`docs/`, README) ;
- contrôles de qualité des données (`check-quality`) ;
- retour critique sur le design et les visualisations.

Pour signaler une vulnérabilité de sécurité, ne pas utiliser une issue publique : voir [SECURITY.md](SECURITY.md).
