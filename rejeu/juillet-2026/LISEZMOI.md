# Rejeu des incendies de Saumos (Gironde) et de Biscarrosse (Landes), 22-26 juillet 2026

- `detections.csv` : détections VIIRS et MODIS lues sur les cartes publiques GWIS/EFFIS (Copernicus). Position à environ 200 m,
  heure de passage à environ 1 h (cartes demandées par créneaux). Météosat n'y figure pas : le vrai robot aurait des alertes plus précoces.
- `vent.json` : vent horaire Open-Meteo (réanalyse) en deux points, un par incendie.
- `danger.json` : niveau « Météo des forêts » en Gironde, archives Météo-France.
- `python scripts/rejouer.py juillet-2026` recalcule les étapes et `bilan.json`. Page : `?rejeu=juillet-2026`.
