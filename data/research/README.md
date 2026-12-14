# Données de recherche pour l’atelier

| Fichier | Contenu | Date |
| --- | --- | --- |
| [universe.csv](universe.csv) | 209 émetteurs, quelques indicateurs de marché et de bilan, et le titre de la dernière actualité disponible | Données observées jusqu’au 11 décembre 2026 |
| [positions.csv](positions.csv) | 12 positions fictives et leur poids dans le portefeuille d’exercice | Simulation |
| [benchmark.csv](benchmark.csv) | 211 constituants et leurs poids de référence, dont deux sans correspondance dans l’univers | 10 décembre 2026 |

Les fichiers sont en CSV UTF-8. Joignez-les sur `issuer_id`. Une valeur vide signifie que la donnée est indisponible. `weight_pct` et les colonnes `*Percent` sont exprimées en pourcentage. `vsBenchmarkPoints` est exprimé en points de pourcentage et les ratios `*ToEbitda` en multiples. Le prix de clôture est en devise locale.

Sources : Financial Modeling Prep pour les données émetteur, les chiffres de marché et les actualités. Un ETF indiciel pour la composition de référence. Le portefeuille est entièrement fictif.

## Historique local du cas Apple

La commande `npm run history` lit les clôtures ajustées quotidiennes de Yahoo Finance sur quinze ans (intervalle 1d, champ adjclose). Le fichier privé `data/local/apple-history.json` contient `dates` (séances ISO, ordre croissant) et `prices` (une liste de prix ajustés en USD par symbole, indexée sur ces dates). Le jour UTC courant et les séances incomplètes sont écartés. Aucune interpolation. Le téléchargement est rejeté si moins de 3 300 séances ou moins de 98 % de la plus longue série sont communes.

Les symboles sont AAPL, ACWI, XLV, XLP, XLI, XLU, XLE, EWJ, EZU, EEM, EWC, EWA, IEF et GLD. Les deux derniers sont facultatifs dans l’optimisation. Les corrélations de Portfolio portent sur les rendements journaliers synchrones. Les covariances annualisées sont en points de pourcentage au carré. Les données FMP de Data restent indépendantes de cet historique.

Le champ privé `funds` du fichier local provient des positions quotidiennes iShares (CSV) et State Street (XLSX). Il contient la date de composition, le lien du fournisseur et les poids en fractions de 1 pour les dix émetteurs suivis par Exclusions. Les codes locaux sont rapprochés par pays, y compris les actions Sony au Japon pour le symbole SONY. Les données sont arrondies par les fournisseurs. Seules les actions détenues directement par les ETF sont comptées. GLD est traité comme de l’or physique. Un fonds absent du champ `funds` est signalé comme inconnu. Relancez `npm run history` pour actualiser les compositions et les cours.

## Remplacer le portefeuille

Utilisez les colonnes `issuer_id,weight_pct`. Chaque identifiant doit figurer une seule fois dans le fichier et exister dans `universe.csv`. Le poids est un pourcentage strictement positif avec un point décimal. Le cumul peut être inférieur à 100 % pour un export partiel. Le backend conserve les poids fournis, avec une tolérance d’arrondi de 0,01 point au-dessus de 100 %. Redémarrez l’API après avoir remplacé le fichier. Le statut de simulation est défini dans `backend/workshop.py` et doit être adapté à la provenance du nouvel export.
