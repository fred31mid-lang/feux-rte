# feux-rte
JF Tixier - décembre 2026
Utilisable uniquement pour un usage privé (cf conditions d'utilisation des prévisions de vents)
Données des ouvrages RTE obtenues sur domaine public : https://openinframap.org/

## Organisation
- `main` : le code, la page et le réseau RTE (mis à jour chaque lundi).
- `donnees` : les résultats du robot (feux, prévisions, vent, historique de 72 h). Un seul commit, remplacé à chaque passage : ne rien y modifier à la main.
- `config/exclusions.json` : sites habituels à ignorer (usines, torchères), pour tous les appareils :
  `[{"nom": "Usine X", "lat": 43.45, "lon": 3.2, "rayon_km": 1.5}]` (rayon de 3 km au plus). Le bouton « Exclusions » de la page prépare cette liste.

## Adresses utiles
- `?test` : données simulées ; `?rejeu=juillet-2026` : incendies de Gironde et des Landes, 22-26 juillet 2026.

## Vérifier le code
`pip install -r requirements.txt`, puis `python tests/test_feux.py` et `python tests/simulation.py`. GitHub les lance aussi à chaque modification.

Autres sources : NASA FIRMS, LSA SAF (Météosat), Open-Meteo, Météo des forêts (Météo-France, Licence Ouverte 2.0), EFFIS/GWIS (Copernicus), IGN.
