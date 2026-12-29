# Japet (projet feux-rte)
Veille des feux près du réseau électrique, Sud-Ouest. Japet est le père de Prométhée.

JFT- décembre 2026
Utilisable uniquement pour un usage privé (cf conditions d'utilisation des prévisions de vents)
Données des ouvrages RTE obtenues sur domaine public : https://openinframap.org/

## Organisation
- `main` : le code, la page et le réseau RTE (mis à jour chaque lundi).
- `donnees` : les résultats du robot (feux, prévisions, vent, historique de 72 h). Un seul commit, remplacé à chaque passage : ne rien y modifier à la main.
- `scripts/analyse.py` : contour et surface, vitesse d'approche, tronçons de ligne exposés, fumée. Ses résultats sont dans `analyse.json` ; `surfaces.json` garde la mémoire des zones brûlées des feux en cours.
- `config/departements.json` : **seul endroit où sont choisis les départements surveillés**. Ajouter ou retirer une ligne (c'est le code qui compte, le nom sert de repère ; `"30": "Gard"`) suffit : zone, réseau RTE, satellites, vent, avions et page suivent. Le réseau RTE est retéléchargé aussitôt (20 min ou plus) et la carte de végétation refaite. Les contours de tous les départements de métropole sont dans `data/departements_france.geojson` (IGN Admin Express 2018, Licence Ouverte).
- `config/exclusions.json` : sites habituels à ignorer (usines, torchères), pour tous les appareils :
  `[{"nom": "Usine X", "lat": 43.45, "lon": 3.2, "rayon_km": 1.5}]` (rayon de 3 km au plus). Le bouton « Exclusions » de la page prépare cette liste.

## Adresses utiles
- `?test` : données simulées ; `?rejeu=juillet-2026` : incendies de Gironde et des Landes, 22-26 juillet 2026.

## ⚠ À renouveler avant le 20 décembre 2027
- **La clé avions** (adsb.lol) : elle expire le 28 décembre 2027. Page [API keys](https://www.adsb.lol/mmb), puis mettre à jour le secret GitHub `ADSBLOL_KEY`. Sans elle, le relevé des avions est moins fiable.
- **Le rafraîchissement toutes les 5 minutes** par [cron-job.org](https://cron-job.org) : renouveler le jeton GitHub utilisé par la tâche. Sans lui, le robot ne passe plus que toutes les 15 minutes environ.

## Rafraichissement
- lancé via https://cron-job.org, toutes les 5 minutes.

## Alarmes
Une détection isolée (un seul passage, non recoupée) est affichée sans alarme ni acquittement, de même que sa prévision. L'alarme se déclenche dès que le feu est vu par deux capteurs ou satellites, sur au moins 2 images espacées de 10 min ou plus, ou si un bombardier d'eau vole bas (moins de 450 m) à moins de 5 km.

## Postes sans nom
Plus de la moitié des postes n'ont pas de nom dans OpenStreetMap. Ils sont affichés « Poste 63 kV (commune de …) » : tension la plus élevée des lignes qui y aboutissent (à défaut, celle du poste), commune fournie par l'API Géo de l'État lors de la mise à jour hebdomadaire du réseau.

## Noms des liaisons
Les liaisons sans nom dans OpenStreetMap sont complétées chaque lundi (`scripts/noms.py`) ; les noms déjà présents ne changent pas.
1. **Code officiel RTE** de l'itinéraire OpenStreetMap, traduit par la [liste publiée par RTE](https://odre.opendatasoft.com/explore/?q=lignes) (données ouvertes ODRÉ).
2. **Postes d'arrivée** : si une seule liaison RTE de même tension relie ces postes, c'est elle. « n° 1 ou 2 » : deux liaisons parallèles, numéro incertain.
3. **Sinon, les lieux** : « Ligne 63 kV (entre Limoux et Quillan) », « (au poste de Limoux) » pour un tronçon interne à un poste.

Contrôle sur les noms déjà connus (décembre 2026) : environ 98 % de concordance pour les méthodes 1 et 2.

## Satellite muet
Si un satellite de la NASA n'envoie plus rien dans le monde depuis plus de 2 jours, la page l'indique à côté de l'heure de mise à jour, sur fond jaune la première semaine. Exemple : Suomi-NPP, sans données depuis le 2 novembre 2026.

## Panne du service de vent
Le robot réessaie deux fois, puis refait ses calculs avec le dernier vent reçu (`vent_feux.json`), pendant 60 min au plus et pour les feux à moins de 15 km d'un point déjà connu. La page l'indique avec l'heure du relevé. Au-delà, elle annonce que les prévisions sont indisponibles.

## Avions
`scripts/avions.py` relève les bombardiers d'eau en vol auprès d'[adsb.lol](https://www.adsb.lol) (données sous licence ODbL 1.0, republiées dans `avions.json` sous la même licence). Secret facultatif : `ADSBLOL_KEY`. Les Canadair sont rarement visibles : l'absence d'avion ne prouve rien. Essai sur les vols réels de juillet 2026, relevés toutes les 5 min : Saumos confirmé à 12 h 55 (alerte à 12 h 02), Biscarrosse à 16 h 25 (départ vers 15 h 45).

## Versions
Le numéro affiché en bas de la légende (V0.1.20, V0.1.21, V0.1.22…) augmente à chaque modification de la page mise en ligne.

## Limites des estimations
- Surface : calculée sur les images VIIRS seulement. Contrôle sur juillet 2026 : 37 700 ha pour 39 800 officiels à Saumos, 4 700 pour 3 600 à Biscarrosse. Météosat seul ne permet pas d'annoncer une surface.
- Prévision : vitesse de tête = 0,045 × vent (km/h) × sécheresse de l'air, entre 0,25 et 5 km/h ; direction du vent à ± 15°. Réglage de décembre 2026 sur 17 incendies de l'été 2026 en France, **sans celui de Saumos** (archives NASA FIRMS et Météosat, vent Météo-France, prévisions rejouées heure par heure) : 95 % des nouveaux foyers étaient dans la zone annoncée 1 à 6 h avant. Sur un feu exceptionnel comme Saumos, un tiers seulement : la zone annoncée est alors un minimum. Un ralentissement avec le temps a été essayé et écarté, car il faisait perdre un quart des foyers de Saumos à 6 h.
- Végétation (V0.1.21) : un seul coefficient par feu, entre 0,7 et 1,35, multiplie la vitesse. C'est la moyenne, sous le vent, de : hors forêt 0,4 ; pins, conifères, coupes et jeunes plantations 1,4 ; feuillus 0,7 ; landes, garrigue et chêne vert 1. Carte `data/vegetation.npz` au pas de 1 km, faite par `scripts/vegetation.py` d'après la BD Forêt V2 de l'IGN (relevés de 2006 à 2019, Licence Ouverte) ; en mer et à l'étranger, pas de correction. Essai sur les mêmes 17 incendies, avec le code du robot : 97,2 % des nouveaux foyers dans la zone annoncée (97,1 % sans correction), zone moyenne de 59 km² au lieu de 70 ; Saumos, jamais utilisé pour le réglage : 47 % au lieu de 36 %. Contrôles : gain conservé en réglant sur 16 feux et en jugeant le 17e ; avec la végétation d'une autre région, il diminue ou disparaît 7 fois sur 8 (effet probable, non prouvé) ; avec une carte retournée il reste presque le même : le détail des parcelles n'apporte rien, inutile de propager le feu parcelle par parcelle. Point faible : peu de feux observés en terrain agricole. **À refaire après l'été 2027.**
- Approche : « stable » veut dire que la distance a varié de moins que la précision du satellite (0,4 km VIIRS, 1 km MODIS, 1,5 km Météosat).
- Fumée : signalée seulement si le foyer est à 1 km ou moins de l'ouvrage et si le vent la porte vers lui (cône de 30°, allongé de l'imprécision de position du satellite). C'est une estimation, non une observation.
- Pylônes : un sur quatre environ porte un numéro dans OpenStreetMap ; rien n'est affiché quand la ligne y est incomplète.

## Vérifier le code
`pip install -r requirements.txt`, puis `python tests/test_feux.py` et `python tests/simulation.py`. GitHub les lance aussi à chaque modification.

Autres sources : NASA FIRMS, LSA SAF (Météosat), vent des modèles AROME/ARPEGE de Météo-France via Open-Meteo (service général d'Open-Meteo en secours, signalé sur la page), Météo des forêts (Météo-France, Licence Ouverte 2.0), EFFIS/GWIS (Copernicus) pour le rejeu, IGN.
