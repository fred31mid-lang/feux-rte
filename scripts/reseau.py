"""Zone surveillee et reseau RTE : lecture, version allegee pour la page, projections. Utilise par tous les autres scripts."""
import os, json, math
import shapely
from shapely.geometry import shape, box, mapping
from pyproj import Transformer

W, S, E, N = -2.2, 42.3, 4.9, 47.2      # zone Occitanie + Nouvelle-Aquitaine (rectangle englobant)
to_l93 = Transformer.from_crs(4326, 2154, always_xy=True).transform
to_wgs = Transformer.from_crs(2154, 4326, always_xy=True).transform

def km(a, b):
    """Distance en km entre deux points (lat, lon) proches."""
    return math.hypot((a[0] - b[0]) * 111.2, (a[1] - b[1]) * 111.2 * math.cos(math.radians((a[0] + b[0]) / 2)))

def projeter(fonction, geom):
    """Applique une projection a une geometrie (remplace shapely.ops.transform, annonce comme obsolete)."""
    return shapely.transform(geom, fonction, interleaved=False)

def lire_zone(chemin="data/zone_sw.geojson"):
    """Union des 20 departements traites (sans 16, 17, 30, 48, 79, 86), ou None si le fichier est illisible."""
    try: return shapely.union_all([shape(f["geometry"]) for f in json.load(open(chemin, encoding="utf-8"))["features"]])
    except Exception as e:
        print("zone_sw.geojson absent ou illisible, pas de filtre par departement :", str(e)[:100]); return None

def libelle(p):
    """Nom affiche d'un ouvrage ; a defaut de nom, son type et sa tension."""
    nom, kv = p.get("nom") or "", p.get("tension_kv")
    if nom and nom != "(sans nom)": return str(nom)
    return ("Poste" if p.get("type") == "substation" else "Ligne") + (f" {kv:g} kV" if isinstance(kv, (int, float)) else "") + " (sans nom)"

def charger(src, zone, dst=None):
    """Ouvrages de la zone : [(geometrie Lambert 93, nom, tension en kV)]. Si dst est donne, ecrit la version legere lue par la page."""
    if not os.path.exists(src):
        print("Fichier absent :", src); return []
    rect, zone_buf = box(W, S, E, N), zone.buffer(0.01) if zone is not None else None      # ~1 km de tolerance (contours simplifies)
    legers, ouvrages = [], []
    for f in json.load(open(src, encoding="utf-8"))["features"]:
        if not f or not f.get("geometry"): continue
        g = shape(f["geometry"])
        if g.is_empty or not g.intersects(rect) or (zone_buf is not None and not g.intersects(zone_buf)): continue
        props = {k: v if isinstance(v, (int, float)) else str(v)[:80] for k, v in (f.get("properties") or {}).items() if v not in (None, "") and k != "dep"}
        if dst:
            light = shapely.set_precision(g.simplify(0.0003), 0.0001)
            if light.is_empty: light = g             # ouvrage de quelques metres : l'arrondi le ferait disparaitre de la carte
            legers.append({"type": "Feature", "properties": props, "geometry": mapping(light)})
        kv = props.get("tension_kv")
        ouvrages.append((projeter(to_l93, g), libelle(props), kv if isinstance(kv, (int, float)) else 0))
    if dst: json.dump({"type": "FeatureCollection", "features": legers}, open(dst, "w"), separators=(",", ":"))
    print(src, ":", len(ouvrages), "objets dans la zone")
    return ouvrages

def ecrire_versions_legeres(dossier="data"):
    """A lancer apres chaque mise a jour du reseau : rte_*.geojson -> rte_*_sw.json."""
    zone = lire_zone(f"{dossier}/zone_sw.geojson")
    for n in ("lines", "sites", "cables"): charger(f"{dossier}/rte_{n}.geojson", zone, f"{dossier}/rte_{n}_sw.json")

if __name__ == "__main__":
    ecrire_versions_legeres()
