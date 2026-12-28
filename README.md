# feux-rte
JFT- décembre 2026
Utilisable uniquement pour un usage privé (cf conditions d'utilisation des prévisions de vents)
Données des ouvrages RTE obtenues sur domaine public : https://openinframap.org/

## Organisation
- `main` : le code, la page et le réseau RTE (mis à jour chaque lundi).
- `donnees` : les résultats du robot (feux, prévisions, vent, historique de 72 h). Un seul commit, remplacé à chaque passage : ne rien y modifier à la main.
- `scripts/analyse.py` : contour et surface, vitesse d'approche, tronçons de ligne exposés, fumée. Ses résultats sont dans `analyse.json` ; `surfaces.json` garde la mémoire des zones brûlées des feux en cours.
- `config/exclusions.json` : sites habituels à ignorer (usines, torchères), pour tous les appareils :
  `[{"nom": "Usine X", "lat": 43.45, "lon": 3.2, "rayon_km": 1.5}]` (rayon de 3 km au plus). Le bouton « Exclusions » de la page prépare cette liste.

## Adresses utiles
- `?test` : données simulées ; `?rejeu=juillet-2026` : incendies de Gironde et des Landes, 22-26 juillet 2026.

## Rafraichissement
- lancé via https://cron-job.org, toutes les 5 minutes.

## Alarmes
Une détection isolée (un seul passage, non recoupée) est affichée sans alarme ni acquittement, de même que sa prévision. L'alarme se déclenche dès que le feu est vu par deux capteurs ou satellites, ou sur au moins 2 images espacées de 10 min ou plus.

## Versions
Le numéro affiché en bas de la légende (V0.1, V0.2…) augmente à chaque modification de la page mise en ligne.

## Limites des estimations
- Surface : calculée sur les images VIIRS seulement. Contrôle sur juillet 2026 : 37 700 ha pour 39 800 officiels à Saumos, 4 700 pour 3 600 à Biscarrosse. Météosat seul ne permet pas d'annoncer une surface.
- Approche : « stable » veut dire que la distance a varié de moins que la précision du satellite (0,4 km VIIRS, 1 km MODIS, 1,5 km Météosat).
- Fumée : signalée seulement si le foyer est à 1 km ou moins de l'ouvrage et si le vent la porte vers lui (cône de 30°, allongé de l'imprécision de position du satellite). C'est une estimation, non une observation.
- Pylônes : un sur quatre environ porte un numéro dans OpenStreetMap ; rien n'est affiché quand la ligne y est incomplète.

## Vérifier le code
`pip install -r requirements.txt`, puis `python tests/test_feux.py` et `python tests/simulation.py`. GitHub les lance aussi à chaque modification.

Autres sources : NASA FIRMS, LSA SAF (Météosat), vent des modèles AROME/ARPEGE de Météo-France via Open-Meteo (service général d'Open-Meteo en secours, signalé sur la page), Météo des forêts (Météo-France, Licence Ouverte 2.0), EFFIS/GWIS (Copernicus), IGN.
