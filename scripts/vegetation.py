"""Carte de vegetation des departements surveilles : part de chaque type par carre de 1 km, d'apres la BD Foret V2 de l'IGN (releves de 2006 a 2019).
Lance par GitHub quand les departements changent (.github/workflows/vegetation.yml) ; ecrit data/vegetation.npz, lu par forecast.py.
La BD Foret est demandee en image : chaque type y a une couleur fixe. Necessite Pillow (installe par ce workflow seulement)."""
import io, math, time, numpy as np, requests, shapely
from PIL import Image
from reseau import CONTOURS, lire_zone, projeter, to_l93

WMS = "https://data.geopf.fr/wms-r/wms"
PAS, PIXEL, COTE = 1000, 50, 50                  # carre de la carte (m), pixel de l'image (m), cote d'une image (km)
MARGE = 30000                                    # metres autour de la zone : un feu voisin peut entrer, une prevision peut sortir
# types : 0 hors foret, 1 pins et autres coniferes, 2 feuillus a feuilles caduques, 3 lande, herbe, foret ouverte, chene vert, 4 coupe ou jeune plantation
COULEURS = {4: ["e5c45d"], 3: ["668040", "ccffbf", "99b3cc", "ffd138", "ffe6bf", "fff9a5"],
            2: ["008c4d", "004d2e", "00ff80", "40ff1c", "915633", "afca59", "00d92f", "ff6633", "ffff00", "00931b", "00b9a8", "ff9833"],
            1: ["8080ff", "bf26ff", "9926ff", "4d33ff", "ff1aff", "734de6", "a666ff", "d999ff", "1ae6e6", "4d80ff", "3399ff", "00929f", "59ffff", "404dff", "ff4033",
                "390bd7", "ff1acd", "8761fa", "ff99ff", "0000ff"]}      # legende publiee par l'IGN, puis teintes de la carte qui n'y figurent pas
TOLERANCE = 400                                  # ecart de couleur admis (carre de la distance) ; au-dela : lisere entre deux types, reparti comme le reste du carre

def image(o, n):
    p = {"SERVICE": "WMS", "VERSION": "1.3.0", "REQUEST": "GetMap", "LAYERS": "LANDCOVER.FORESTINVENTORY.V2", "STYLES": "", "FORMAT": "image/png", "TRANSPARENT": "TRUE",
         "CRS": "EPSG:2154", "BBOX": f"{o},{n - COTE * 1000},{o + COTE * 1000},{n}", "WIDTH": COTE * 1000 // PIXEL, "HEIGHT": COTE * 1000 // PIXEL}
    for attente in (0, 10, 30, 60):
        time.sleep(attente)
        try:
            r = requests.get(WMS, params=p, timeout=120); r.raise_for_status()
            return np.asarray(Image.open(io.BytesIO(r.content)).convert("RGBA")).astype(int)
        except Exception as e: print("Image", o, n, "erreur :", str(e)[:150])
    raise SystemExit("BD Foret injoignable : carte precedente conservee")

def types(im):
    """Type de chaque pixel ; -1 = couleur non reconnue."""
    pal = np.array([[int(h[i:i + 2], 16) for i in (0, 2, 4)] for t in COULEURS for h in COULEURS[t]]); quoi = np.array([t for t in COULEURS for _ in COULEURS[t]])
    out, foret = np.zeros(im.shape[:2], int), im[:, :, 3] >= 128
    teintes, inv = np.unique(im[foret][:, :3], axis=0, return_inverse=True)
    if len(teintes):
        d = ((teintes[:, None] - pal[None]) ** 2).sum(-1); out[foret] = np.where(d.min(1) <= TOLERANCE, quoi[d.argmin(1)], -1)[inv.ravel()]
    return out

def parts(t):
    """Pourcentage de chaque type par carre de 1 km : tableau (lignes, colonnes, 5)."""
    k = PAS // PIXEL; n = t.shape[0] // k
    b = np.stack([(t == c).reshape(n, k, n, k).sum((1, 3)) for c in (0, 1, 2, 3, 4, -1)], -1).astype(float)
    foret = b[:, :, 1:5].sum(-1, keepdims=True); b[:, :, 1:5] *= 1 + np.divide(b[:, :, 5:], foret, out=np.zeros_like(foret), where=foret > 0)
    s = b[:, :, :5].sum(-1, keepdims=True); return np.where(s > 0, 100 * b[:, :, :5] / np.maximum(s, 1), 255)

def main():
    zone = projeter(to_l93, lire_zone()).buffer(MARGE); france = projeter(to_l93, shapely.union_all(list(CONTOURS.values()))); C = COTE * 1000
    o, s, e, n = zone.bounds; o, s, e, n = math.floor(o / C) * C, math.floor(s / C) * C, math.ceil(e / C) * C, math.ceil(n / C) * C
    carte = np.full((round((n - s) / PAS), round((e - o) / PAS), 5), 255, np.uint8); vus = perdus = 0
    for y in range(n, s, -C):
        for x in range(o, e, C):
            if not shapely.box(x, y - C, x + C, y).intersects(zone.intersection(france)): continue
            t = types(image(x, y)); vus += (t != 0).sum(); perdus += (t < 0).sum(); i, j = (n - y) // PAS, (x - o) // PAS
            carte[i:i + COTE, j:j + COTE] = np.round(parts(t))
    ys, xs = np.mgrid[0:carte.shape[0], 0:carte.shape[1]]                        # hors de France (mer, Espagne) la BD Foret est vide : 255 = inconnu, et non « pas de foret »
    carte[~shapely.contains_xy(france.intersection(zone), o + (xs + .5) * PAS, n - (ys + .5) * PAS)] = 255
    ok = carte[carte[:, :, 0] != 255]; print("Vegetation :", len(ok), "km2 |", dict(zip(("hors foret", "pins", "feuillus", "landes", "coupes"), ok.mean(0).round(1).tolist())), "% | couleurs non reconnues", f"{perdus / max(1, vus):.0%} des pixels de foret")
    if not vus or perdus > .6 * vus: raise SystemExit("Couleurs de la BD Foret non reconnues (l'IGN a pu les changer) : carte precedente conservee")
    np.savez_compressed("data/vegetation.npz", parts=carte, origine=np.array([o, n]), pas=PAS)

if __name__ == "__main__": main()
