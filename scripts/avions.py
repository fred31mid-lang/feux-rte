"""Bombardiers d'eau en vol (adsb.lol, donnees ouvertes ODbL 1.0) : ils confirment un feu isole, ils n'en revelent jamais un a eux seuls.
Limites mesurees sur juillet 2026 : Dash et Air Tractor bien visibles, Canadair presque jamais ; l'absence d'avion ne prouve donc rien.
Cle facultative : secret ADSBLOL_KEY (sans cle, 500 requetes par jour et par adresse, partagees avec d'autres utilisateurs de GitHub)."""
import os, datetime as dt
import requests
from reseau import W, S, E, N

CENTRE, RAYON_NM = (44.7, 1.35), 215               # un seul cercle couvre toute la zone (250 milles au plus)
BAS_M = 450                                        # hauteur au-dessus du sol : au-dessous, l'avion largue, ecope ou se pose
FEU_KM = 5                                         # distance avion - foyer pour confirmer
AVANT_H, GARDE_H = 2, 16                           # passage retenu s'il date de moins de 2 h avant la 1re detection ; memoire de 16 h, comme les feux
AERODROMES = [(44.828, -.715, 9), (43.629, 1.364, 9), (44.533, -1.125, 5), (43.545, 1.367, 5), (43.38, -.418, 5), (43.468, -1.523, 5), (42.74, 2.87, 5), (43.216, 2.306, 5), (43.324, 3.353, 5),
              (43.576, 3.963, 5), (43.757, 4.416, 6), (44.408, 2.483, 5), (44.825, .519, 5), (45.198, .816, 5), (44.175, .59, 5), (43.912, -.507, 5), (43.556, 2.289, 5), (45.863, 1.179, 5),
              (45.04, 1.486, 5), (44.897, 2.417, 5), (45.729, .221, 5), (43.179, -.006, 5), (44.65, -.6, 4), (44.07, 4.14, 5)]      # latitude, longitude, rayon ignore (km)
NOMS = {"CL2T": "Canadair", "CL2P": "Canadair", "DH8D": "Dash", "AT8T": "Air Tractor"}

def km(a, b, c, d):
    import math
    return math.hypot((a - c) * 111.2, (b - d) * 111.2 * math.cos(math.radians(a)))

def bombardier(a):
    t, r = a.get("t") or "", a.get("r") or ""
    return t.startswith(("CL2", "CL4", "AT8")) or (t == "DH8D" and r.startswith("F-ZB"))          # les autres Dash 8 Q400 sont des avions de ligne

def altitude_m(a):
    """Altitude au-dessus de la mer (GPS si possible) ; None si inconnue, "sol" si l'avion est pose."""
    if a.get("alt_baro") == "ground": return "sol"
    if isinstance(a.get("alt_geom"), (int, float)): return a["alt_geom"] * 0.3048 - 50            # le GPS mesure par rapport a l'ellipsoide, 50 m sous la mer ici
    return a["alt_baro"] * 0.3048 if isinstance(a.get("alt_baro"), (int, float)) else None

def reliefs(points):
    """Altitude du sol (m) sous chaque point ; 0 si le service ne repond pas : en montagne l'avion parait alors plus haut, donc sans effet."""
    try:
        r = requests.get("https://api.open-meteo.com/v1/elevation", params={"latitude": ",".join(f"{p[0]:.4f}" for p in points), "longitude": ",".join(f"{p[1]:.4f}" for p in points)}, timeout=20)
        r.raise_for_status(); return [x or 0 for x in r.json()["elevation"]]
    except Exception as e: print("Avions : relief indisponible,", str(e)[:80]); return [0] * len(points)

def trier(liste, now, relief=reliefs):
    """Bombardiers d'eau en vol dans la zone, a partir de la reponse d'adsb.lol."""
    out = []
    for a in liste:
        la, lo, z = a.get("lat"), a.get("lon"), altitude_m(a)
        if not bombardier(a) or la is None or lo is None or z in (None, "sol") or not (S <= la <= N and W <= lo <= E) or a.get("seen_pos", 0) > 120: continue
        t = now - dt.timedelta(seconds=a.get("seen_pos", 0))
        out.append({"r": (a.get("r") or a.get("hex") or "?")[:10], "n": NOMS.get(a["t"], "Air Tractor" if a["t"].startswith("AT8") else "Canadair"), "v": (a.get("flight") or "").strip()[:10],
                    "la": round(la, 4), "lo": round(lo, 4), "cap": round(a.get("track") or 0), "t": t.strftime("%Y-%m-%d %H:%M"), "z": z})
    for x, sol in zip(out, relief([(x["la"], x["lo"]) for x in out]) if out else []):
        x["h"] = max(0, round(x.pop("z") - sol)); x["bas"] = x["h"] <= BAS_M and all(km(x["la"], x["lo"], a, b) > r for a, b, r in AERODROMES)
    return out

def relever(ancien, now):
    """Interroge adsb.lol. ancien = contenu precedent d'avions.json. En panne : les passages connus sont gardes et "ok" vaut False."""
    lim = (now - dt.timedelta(hours=GARDE_H)).strftime("%Y-%m-%d %H:%M"); passages = [p for p in (ancien.get("passages") or []) if p["t"] >= lim]
    cle = os.environ.get("ADSBLOL_KEY", "").strip(); base = os.environ.get("ADSB_BASE", "https://api.adsb.lol")
    try:
        r = requests.get(f"{base}/v2/lat/{CENTRE[0]}/lon/{CENTRE[1]}/dist/{RAYON_NM}", timeout=20, headers={"User-Agent": "feux-rte (github.com/fred31mid-lang/feux-rte)", **({"x-api-key": cle} if cle else {})})
        if r.status_code == 429: raise RuntimeError("quota journalier atteint" + ("" if cle else " (pas de cle ADSBLOL_KEY)"))
        if r.status_code in (401, 403): raise RuntimeError(f"cle refusee (HTTP {r.status_code})")
        r.raise_for_status(); tous = r.json()["ac"]; vols = trier(tous, now)
    except Exception as e:
        print("Avions : erreur", str(e).replace(cle, "***")[:150] if cle else str(e)[:150]); return {"maj": now.isoformat(), "ok": False, "vols": [], "passages": passages}
    passages += [{k: v[k] for k in ("r", "n", "la", "lo", "h", "t")} for v in vols if v["bas"]]
    print("Avions :", len(tous), "avions recus,", len(vols), "bombardier(s) d'eau dont", sum(v["bas"] for v in vols), "a basse hauteur", "(avec cle)" if cle else "(sans cle)")
    return {"maj": now.isoformat(), "ok": True, "vols": vols, "passages": passages[-600:]}

def pres_du_feu(points, premiere, passages):
    """Dernier passage a basse hauteur a moins de 5 km d'un des points [(lat, lon)] du feu, ou None."""
    lim = (premiere - dt.timedelta(hours=AVANT_H)).strftime("%Y-%m-%d %H:%M")
    ok = [(p, min(km(p["la"], p["lo"], la, lo) for la, lo in points)) for p in passages if p["t"] >= lim]
    ok = [(p, d) for p, d in ok if d <= FEU_KM]
    if not ok: return None
    p, d = max(ok, key=lambda x: x[0]["t"]); return {"n": p["n"], "r": p["r"], "t": p["t"], "d": round(d, 1), "nb": len({q["t"] for q, _ in ok})}
