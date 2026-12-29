"""Noms des liaisons sans nom dans OpenStreetMap, lors de la mise a jour hebdomadaire du reseau.
1. Code officiel RTE porte par l'itineraire OpenStreetMap (ref:FR:RTE), traduit par la liste des liaisons publiee par RTE (ODRE, Licence Ouverte).
2. A defaut, postes ou la ligne aboutit : si une seule liaison RTE de meme tension relie exactement ces postes, c'est elle.
3. A defaut, lieux d'arrivee : « Ligne 63 kV (entre Limoux et Quillan) ».
Les noms presents dans OpenStreetMap ne sont jamais modifies. Resultat dans les proprietes nom_rte ou lieux (voir reseau.libelle)."""
import collections, difflib, re, unicodedata, requests
from shapely.geometry import Point, shape
from shapely.strtree import STRtree
from reseau import W, S, E, N, projeter, sans_nom, to_l93, de

ODRE = "https://odre.opendatasoft.com/api/explore/v2.1/catalog/datasets/{}/exports/json"
SOURCE = "RTE, donnees ouvertes (ODRE)"
ACCROCHE_M, SITE_M = 40, 150      # une ligne arrive a un poste a moins de 40 m ; des postes a moins de 150 m forment un seul site
VIDES = set("poste electrique portique liaison ligne de du des d la le les l sur sous en et lez aux au mer bains ville nord sud est ouest client res rte sncf piquage cable st ste saint sainte source ext exterieur".split())

def mots(s):
    """Mots distinctifs d'un nom : sans accents, articles, numeros, tensions ni precisions entre parentheses."""
    s = unicodedata.normalize("NFD", re.sub(r"\(.*?\)", " ", s).lower()).encode("ascii", "ignore").decode()
    return frozenset(w for w in re.split(r"[^a-z0-9]+", s) if len(w) > 2 and w not in VIDES and not re.fullmatch(r"n?\d+(kv)?", w))

def proches(a, b): return a == b or (len(a) > 4 and difflib.SequenceMatcher(None, a, b).ratio() >= .86)

# ---------- liste RTE ----------
def liste_rte():
    """({code: nom de liaison}, [noms de postes]) publies par RTE, ou ({}, []) si le service ne repond pas."""
    codes, postes = {}, []
    try:
        for jeu in ("lignes-aeriennes-rte-nv", "lignes-souterraines-rte-nv"):
            r = requests.get(ODRE.format(jeu), timeout=120); r.raise_for_status()
            for l in r.json():
                for c, n in (("code_ligne", "nom_ligne"), ("code_ligne", "nom_ouvrage_1"), *((f"identification_{i}", f"nom_ouvrage_{i}") for i in range(2, 6))):
                    if l.get(c) and l.get(n): codes.setdefault(l[c].strip(), l[n].strip())
        r = requests.get(ODRE.format("postes-electriques-rte"), timeout=120); r.raise_for_status()
        postes = sorted({l["nom_poste"].strip() for l in r.json() if l.get("nom_poste")})
    except Exception as e: print("Liste RTE (ODRE) : erreur", str(e)[:120]); return {}, []
    print("Liste RTE :", len(codes), "liaisons,", len(postes), "postes"); return codes, postes

def requete_itineraires(_=None):
    b = f"({S},{W},{N},{E})"
    return f'[out:json][timeout:240];(rel["route"="power"]{b};rel["power"="circuit"]{b};);out body;'

def itineraires(relations, codes):
    """{identifiant du troncon: {noms RTE bruts}} d'apres les codes RTE des itineraires, a defaut leur nom."""
    out = collections.defaultdict(set)
    for r in relations or []:
        t = r.get("tags", {}); noms = [codes[c.strip()] for c in re.split("[;,]", t.get("ref:FR:RTE", "")) if c.strip() in codes] or ([t["name"]] if t.get("name") else [])
        for m in r.get("members", []):
            if m["type"] == "way": out[m["ref"]].update(noms)
    return out

# ---------- mise en forme ----------
PETITS = {"de", "du", "des", "d", "la", "le", "les", "l", "sur", "sous", "en", "et", "lez", "aux", "au"}
def joli(s):
    """« BREUIL (LE) » -> « Le Breuil » ; « ST-VICTOR » -> « Saint-Victor »."""
    s = re.sub(r"^(.*\S)\s*\((LE|LA|LES|L)'?\)$", lambda m: m[2] + ("'" if m[2].upper() == "L" else " ") + m[1], s.strip(), flags=re.I)
    s = re.sub(r"^(.+?)\s*\(\1\)$", r"\1", s)
    if s != s.upper(): return s
    s = re.sub(r"\bSTE(?=[- ])", "SAINTE", re.sub(r"\bST(?=[- ])", "SAINT", s))
    m = re.split(r"([^\w]+)", s)
    return "".join(w if not w.isalpha() or w in ("RTE", "SNCF", "EDF", "TGV") else w.lower() if i and w.lower() in PETITS and "(" not in m[i - 1] else w.capitalize() for i, w in enumerate(m))

def couper(s, postes):
    """Separe les postes d'un nom RTE. Le tiret sert aussi dans les noms (« COLAYRAC-PONT-DU-CASSE ») : on s'aide de la liste des postes."""
    s = re.sub(r"\)(?=\S)", ") ", s); morceaux = []
    for bloc in re.split(r"\s+-\s*|\s*-\s+", s):
        t = bloc.split("-"); i = 0; libre = []
        while i < len(t):
            j = next((j for j in range(len(t), i, -1) if "-".join(t[i:j]).strip() in postes), None)
            if j is None: libre.append(t[i]); i += 1; continue
            if libre: morceaux.append("-".join(libre)); libre = []
            morceaux.append("-".join(t[i:j])); i = j
        if libre: morceaux.append("-".join(libre))
    return [m.strip() for m in morceaux if m.strip()]

def lire_nom(n):
    """« LIAISON 63kV N0 1 A-B » -> (63, "1", "A-B"), ou None si le nom n'a pas cette forme."""
    m = re.match(r"^\s*LIAISON\s+(\d+)\s*kV\s*(?:N(?:\s*[0O]\s+|\s*°\s*|\s+)(\d+))?\s*(.+)$", n, re.I)
    return (int(m[1]), m[2], m[3].strip()) if m else None

def rediger(noms, postes, sur=True):
    """Un ou plusieurs noms RTE bruts -> texte affiche. sur=False : un seul de ces numeros est le bon (« n° 1 ou 2 »)."""
    groupes = collections.OrderedDict()
    for n in sorted(noms):
        l = lire_nom(n); cle = (l[0], " - ".join(joli(x) for x in couper(l[2], postes))) if l else (None, n)
        groupes.setdefault(cle, set()).add(l[1] if l else None)
    out = []
    for (kv, lieux), nums in groupes.items():
        nums = sorted(x for x in nums if x)
        out.append(lieux if kv is None else f"Liaison {kv} kV" + (f" n° {(' et ' if sur else ' ou ').join(nums)}" if nums else "") + f" {lieux}")
    return (" ; " if sur else " ou ").join(out)

# ---------- reseau ----------
class Union:
    def __init__(self, n): self.p = list(range(n))
    def __call__(self, x):
        while self.p[x] != x: self.p[x] = self.p[self.p[x]]; x = self.p[x]
        return x
    def lier(self, a, b): self.p[self(a)] = self(b)

def nommer(lignes, postes, codes, noms_postes, itin, anciens=None):
    """Complete les liaisons sans nom. anciens = {identifiant OSM: nom_rte} de la mise a jour precedente, garde si la liste RTE est indisponible."""
    anciens, noms_postes = anciens or {}, set(noms_postes)
    for f in lignes:
        for k in ("nom_rte", "nom_source", "lieux"): f["properties"].pop(k, None)
    # sites : postes contigus reunis, avec leurs mots (nom, commune) et le lieu a afficher
    gp = [projeter(to_l93, shape(p["geometry"])) for p in postes]; ap, su = STRtree(gp), Union(len(gp)); mots_site, lieu = collections.defaultdict(set), {}
    for i, g in enumerate(gp):
        for j in ap.query(g.buffer(SITE_M), predicate="intersects"): su.lier(i, int(j))
    for i, p in enumerate(postes):
        q, s = p["properties"], su(i)
        if not sans_nom(q):
            mots_site[s].add(mots(q["nom"])); lieu[s] = re.sub(r"^Poste (?:RTE )?(?:[ée]lectrique )?(de |d'|du |des |- )?", lambda m: {"du ": "Le ", "des ": "Les "}.get((m[1] or "").lower(), ""), q["nom"], flags=re.I).strip() or q["nom"]
        if q.get("commune"): mots_site[s].add(mots(q["commune"])); lieu.setdefault(s, q["commune"])
    def site(xy):
        r = ap.query(Point(xy).buffer(ACCROCHE_M), predicate="intersects"); return su(int(r[0])) if len(r) else None
    # liaisons : troncons de meme tension relies hors poste (un bout peut toucher un autre troncon en son milieu : piquage)
    T = []
    for f in lignes:
        g = projeter(to_l93, shape(f["geometry"]))
        if g.geom_type == "LineString":
            c = [(round(x), round(y)) for x, y in g.coords]; T.append({"p": f["properties"], "c": c, "b": [(c[0], site(c[0])), (c[-1], site(c[-1]))], "kv": f["properties"].get("tension_kv")})
    sommets, ul = collections.defaultdict(set), Union(len(T))
    for i, t in enumerate(T):
        for c in t["c"]: sommets[(c, t["kv"])].add(i)
    interne = [t["b"][0][1] is not None and t["b"][0][1] == t["b"][1][1] for t in T]
    for i, t in enumerate(T):
        for c, s in t["b"]:
            if s is None:
                for j in sommets[(c, t["kv"])]: ul.lier(i, j)
    groupes = collections.defaultdict(list)
    for i in range(len(T)): groupes[ul(i)].append(i)
    rte = collections.defaultdict(list)
    for n in set(codes.values()):
        l = lire_nom(n)
        if l and mots(l[2]): rte[l[0]].append((n, mots(l[2])))
    def deduire(sites, kv):
        """Noms RTE de cette tension qui citent tous ces postes, et rien d'autre."""
        ok = []
        for n, w in rte.get(int(kv or 0), []):
            vus = []
            for s in sites:
                r = max((frozenset(x for x in w if any(proches(x, y) for y in m)) for m in mots_site[s] if m and all(any(proches(x, y) for x in w) for y in m)), key=len, default=None)
                if not r: break
                vus.append(r)
            else:
                if len(set(vus)) >= 2 and frozenset().union(*vus) == w: ok.append(n)
        return ok if len({mots(lire_nom(n)[2]) for n in ok}) == 1 else []
    bilan = collections.Counter()
    for ids in groupes.values():
        sites = {s for i in ids for _, s in T[i]["b"] if s is not None}; tous_internes = all(interne[i] for i in ids); trouve = None
        for i in ids:
            p = T[i]["p"]
            if not sans_nom(p): continue
            ident = int(p["osm"].rsplit("/", 1)[-1]); direct = set(itin.get(ident, ())) or {codes[c.strip()] for c in (p.get("ref") or "").split(";") if c.strip() in codes}
            if direct: p["nom_rte"], p["nom_source"] = rediger(direct, noms_postes), SOURCE; bilan["code"] += 1; continue
            if not codes and p["osm"] in anciens: p["nom_rte"], p["nom_source"] = anciens[p["osm"]], SOURCE; bilan["precedent"] += 1; continue
            if codes and not tous_internes and 2 <= len(sites) <= 5:
                if trouve is None: trouve = deduire(sites, T[i]["kv"])
                if trouve: p["nom_rte"], p["nom_source"] = rediger(trouve, noms_postes, sur=False), SOURCE + ", deduit des postes d'arrivee"; bilan["postes"] += 1; continue
            noms = sorted({lieu[s] for s in sites if s in lieu})
            if noms:
                p["lieux"] = f"au poste {de(noms[0])}" if tous_internes else f"vers {noms[0]}" if len(noms) == 1 else "entre " + ", ".join(noms[:3][:-1]) + (" et " + noms[:3][-1] if len(noms) <= 3 else f", {noms[2]}…"); bilan["lieux"] += 1
            else: bilan["rien"] += 1
    print("Noms des liaisons :", dict(bilan)); return bilan
