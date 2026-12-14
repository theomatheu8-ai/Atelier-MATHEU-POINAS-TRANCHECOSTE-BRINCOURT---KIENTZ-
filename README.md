# Meridian · Atelier de gestion de portefeuille

Kit de démarrage de l’atelier de Centrale Marseille.

**Sujet libre** : chaque équipe choisit son projet, son approche, ses outils et son interface.

Le kit est un point de départ facultatif : un jeu de données de marché avec un portefeuille fictif, une API Python qui les sert et un tableau de bord d’exemple. Vous pouvez le prolonger, le détourner ou repartir de zéro.

## Démarrer

Utilisez **Node.js 24 avec npm** et **Python 3.9 ou supérieur**. Le serveur utilise uniquement la bibliothèque standard Python. Aucune clé API n’est requise pour démarrer.

**Windows** — Double-cliquez sur `Demarrer.cmd` à la racine du dossier, ou tapez `npm.cmd start` dans PowerShell. Le fichier fonctionne même si PowerShell bloque `npm.ps1`.

**macOS et Linux** — Ouvrez un terminal à la racine du projet et lancez `npm start`.

Le premier démarrage nécessite Internet. Le lanceur installe les versions du fichier `package-lock.json`, y compris **Manrope**, **Lucide**, Vite et TypeScript. Les feuilles CSS sont incluses dans le dépôt. Le lanceur récupère ensuite l’historique Apple s’il manque et démarre le site. Les lancements suivants réutilisent l’installation tant que les dépendances restent identiques. Fermez le serveur précédent avec Ctrl+C avant une mise à jour.

Si vous utilisez déjà Conda, vous pouvez installer Node.js et Python dans un environnement isolé depuis un terminal Conda.

```sh
conda env create -f .environnement/environment.yml
conda activate meridian
npm start
```

Le lanceur cherche Python dans `.venv`, l’environnement actif, les commandes système puis les installations usuelles d’Anaconda sous Windows. Si besoin, définissez la variable d’environnement `MERIDIAN_PYTHON` avec le chemin complet de l’exécutable Python. Pour une deuxième copie du projet, choisissez un autre port d’API via `MERIDIAN_API_PORT` (4178 par défaut).

Pour une installation manuelle, `npm ci --include=dev --include=optional` réinstalle les paquets. Utilisez ensuite `npm run dev` pour lancer le site sans télécharger les historiques, ou `npm run setup` pour préparer l’environnement sans lancer le serveur.

Ouvrez l’adresse locale affichée par Vite. **Overview** rassemble la performance simulée, l’allocation cible et le risque Apple si l’historique local existe. Sans historique, l’accueil ouvre **Investment**, qui compare le portefeuille fictif à son indice de référence par titre, secteur et pays. **Research** permet de filtrer l’univers et d’ouvrir les fiches FMP. Le raccourci Ctrl K ouvre la recherche d’émetteurs. En local, Vite démarre avec le serveur de données et lui transmet la requête `/api/workshop.json`.

| Dossier | Rôle |
| --- | --- |
| `frontend/` | Navigation, tableau de bord, fiches émetteurs et types du JSON de l’API |
| `backend/` | API Python, validation des CSV, calcul des expositions et export JSON |
| `data/research/` | Instantané CSV et dictionnaire |

Dans **Data**, choisissez un secteur ou les positions fictives, puis cliquez sur une case de la matrice. La colonne définit l’axe X et la ligne l’axe Y du nuage de points. Les statistiques, l’histogramme et les médianes sectorielles portent sur l’indicateur Y, avec le même poids pour chaque émetteur. Cliquez sur un point pour ouvrir la fiche de l’émetteur.

La matrice compare les indicateurs entre émetteurs à la date de l’instantané. Pearson utilise les valeurs brutes et Spearman leurs rangs moyens en cas d’égalité. Chaque paire requiert au moins trois observations complètes et deux variables non constantes. L’écart-type décrit la dispersion entre émetteurs. Le jeu de données ne contient pas les séries historiques nécessaires au calcul de la volatilité dans le temps.

Pour lancer seulement l’API, utilisez `npm run dev:backend`, puis ouvrez `http://127.0.0.1:4178/api/workshop.json`.

## Cas Apple · Portfolio et Backtest & Benchmarks

Lancez `npm run history` pour créer ou actualiser `data/local/apple-history.json`, puis `npm run dev`. Rechargez la page après une actualisation des cours. Sous Windows, utilisez `npm.cmd` si PowerShell bloque `npm.ps1`. Le téléchargement requiert un accès à Yahoo Finance. Un échec conserve le dernier fichier valide. Les cours privés sont servis en local sur `/api/history.json` et restent hors de l’export statique. Sur une démo statique, ouvrez le JSON généré localement depuis un des deux onglets. Le navigateur traite ce fichier en mémoire.

**Portfolio** part d’un cas fictif de 10 M USD initialement investis dans Apple. Par défaut, 30 % du portefeuille restent directement investis dans Apple à chaque rééquilibrage. Le plafond de 15 % par ETF porte sur les 70 % à réinvestir, soit 10,5 % du portefeuille par ETF. Les paramètres et le modèle choisi sont partagés entre les deux onglets jusqu’au rechargement. Appliquez les paramètres avant de changer d’onglet. L’export CSV donne les cibles brutes du jour, avant frais et couverture.

**Backtest & Benchmarks** réestime les allocations sur 504 rendements passés avec un décalage d’une séance. Il rééquilibre toutes les 63 séances, laisse dériver les poids entre deux arbitrages et compte 252 séances par an. Les trois références sont Apple seul, l’ETF ACWI seul et le mélange passif au même poids direct d’Apple. Les deux couvertures s’appliquent au modèle CVaR. Les primes et valorisations quotidiennes sont théoriques. Les coûts par défaut sont de 5 points de base par côté sur les montants achetés et vendus, diversification initiale comprise.

Pour modifier le modèle, changez `estimate` dans `frontend/allocation.ts`. Cette fonction reçoit une matrice de rendements décimaux journaliers. Les deux premières colonnes sont AAPL et ACWI. Les poids renvoyés suivent le même ordre et incluent la part Apple. La variance tient compte des covariances avec Apple. La minimisation de la CVaR historique à 95 % est une approximation par sous-gradient projeté. Le moteur de simulation et de couverture est dans `frontend/backtest.ts`. Les tests financiers se trouvent dans `test/allocation.test.ts`.

Les ETF sont choisis a priori pour l’exercice. La simulation ne reconstitue ni les composants historiques de chaque fonds, ni les alertes disponibles à chaque date. L’impôt, le glissement de prix, les fourchettes des options et les contraintes de liquidité sont omis.

### Exclusions et exposition indirecte

**Exclusions & News** démarre avec des exemples identifiés comme tels. **Recalculate with RSS** interroge Google News sur les dix émetteurs suivis, avec un cache de dix minutes et des exemples de secours. La notation des titres est heuristique. **Apply to Portfolio** active les dernières exclusions calculées. Les poids du portefeuille de démonstration de dix actions restent distincts des poids optimisés. Un objectif Apple strictement positif saisi dans Exclusions remplace la cible de Portfolio pour le calcul filtré. Sans dérogation, une exclusion d’Apple ramène le poids direct à zéro.

Les ETF comportant un émetteur exclu, ainsi que ceux dont les positions sont indisponibles, sont écartés quand il existe au moins une exclusion. Si un plafond empêche de répartir le capital, Portfolio affiche la contrainte à revoir. La comparaison historique conserve le mandat d’origine pour éviter d’utiliser une information future.

**Allow ACWI in sleeve** autorise aussi ACWI dans la poche optimisée. Le benchmark passif reste disponible indépendamment du filtrage. L’exposition Apple additionne le poids direct et, pour chaque ETF, son poids multiplié par la fraction Apple publiée. Le choc Apple utilise cette même exposition. Le détail des sources précise les dates et signale les positions inconnues.

## Travailler en équipe

1. Vérifiez le nom du fork avec `git remote get-url origin` et votre connexion GitHub avec `gh auth status`. Connectez-vous via `gh auth login --web --git-protocol https` si nécessaire.
2. Faites créer la première issue dans votre fork depuis Orca avec le skill `github-issues`. Si l’onglet Issues manque, le propriétaire l’active dans **Settings → General → Features**.
3. Travaillez sur une branche, relisez le diff, puis utilisez le skill `git-commit`. Ouvrez la PR vers le `main` de votre fork. Une autre personne relit et teste le changement.
4. Si vous voulez visualiser les branches dans Orca, cherchez **Git Graph** dans **Settings → Plugins**. Les deux skills de travail sont versionnés dans le dépôt. Codex et OpenCode les trouvent sous `.agents/skills/`, Claude Code sous `.claude/skills/`.

```sh
npm test
npm run build
```

## Données

Les [CSV de recherche](data/research/) sont inclus dans le clone. Ils donnent les indicateurs de synthèse des 209 émetteurs et les poids des 211 constituants du benchmark. Le fichier [positions.csv](data/research/positions.csv) contient 12 positions fictives. Le portefeuille est entièrement fictif. Le [dictionnaire](data/research/README.md) précise les colonnes, leurs unités et le traitement des données manquantes. Placez les exports dont l’usage est limité dans `data/local/`, en dehors du front public et selon les droits des sources. Gardez les clés d’API (modèles, fournisseurs de données) dans l’environnement de votre serveur ou de votre script local, jamais dans le code.

## Publier une démo

Sur votre fork public, le propriétaire active **Actions**, puis choisit **GitHub Actions** dans **Settings → Pages → Build and deployment → Source**. Dans **Actions → Déployer sur GitHub Pages**, lancez **Run workflow** sur `main`.

Le job publie le dossier `dist/`. Son résultat contient le lien public. Les merges suivants dans `main` redéploient le front. GitHub Pages sert des fichiers statiques. Pendant le build, le backend génère `dist/api/workshop.json` avec la même structure que l’API locale. Le front lit ce fichier dans la démo publiée. Pour la soutenance, faites tourner en local les appels qui demandent une clé. Si vous publiez un scénario préenregistré, indiquez-le dans votre interface.

## Soutenance de janvier

Présentez votre projet sur un cas concret : le problème choisi, ce que vous avez construit, comment vérifier un résultat important et quel choix a le plus compté. Pour la séance de démarrage, visez un premier parcours utilisable et une PR qui permet de reprendre le travail.
