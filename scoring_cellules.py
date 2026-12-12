# -*- coding: utf-8 -*-
"""
scoring_cellules.py
Enrichit les cellules orageuses detectees avec un indice de confiance multi-modeles
(AROME, ICON-D2, ARPEGE, ECMWF) via Open-Meteo (previsions live ou archive).
"""

from datetime import datetime, timedelta, timezone
import certifi
import requests

MODELES_SCORING = [
    "meteofrance_arome_france",
    "icon_d2",
    "meteofrance_arpege_europe",
    "ecmwf_ifs025",
]

URL_LIVE = "https://api.open-meteo.com/v1/forecast"
URL_HISTORIQUE = "https://historical-forecast-api.open-meteo.com/v1/forecast"

TAILLE_LOT_OPEN_METEO = 40
TIMEOUT_OPEN_METEO = (8, 25)


def _cle_coord(lat: float, lon: float) -> tuple:
    """Arrondit a 0.05 deg (~5 km) pour dedupliquer les centroides proches."""
    return (round(round(lat * 20.0) / 20.0, 2), round(round(lon * 20.0) / 20.0, 2))


def _evaluer_modele(cape, precip) -> bool | None:
    """Retourne True si le modele confirme la convection, False sinon, None si absent."""
    if cape is None:
        return None
    if cape >= 500.0:
        return True
    if cape >= 300.0 and precip is not None and precip >= 0.5:
        return True
    return False


def enrichir_confiance_previsions(
    previsions_liste: list,
    session: requests.Session | None = None,
) -> list:
    """Interroge Open-Meteo par lots sur les centroides des cellules et ajoute
    arome_confirme, score_modeles, nb_modeles_eval et confiance sur chaque cellule."""
    toutes_cellules = []
    dates_valides = []

    for prev in previsions_liste:
        validite_utc = prev.get("validite_utc")
        if not validite_utc:
            continue
        heure_cle = validite_utc[:13] + ":00"
        try:
            dt_val = datetime.strptime(validite_utc[:10], "%Y-%m-%d").date()
            dates_valides.append(dt_val)
        except ValueError:
            continue
        for cell in prev.get("cellules", []):
            lat = cell.get("lat_centre")
            lon = cell.get("lon_centre")
            if lat is not None and lon is not None:
                toutes_cellules.append((cell, heure_cle, _cle_coord(float(lat), float(lon))))

    if not toutes_cellules:
        return previsions_liste

    coords_uniques = sorted({coord for _, _, coord in toutes_cellules})
    max_date = max(dates_valides)
    min_date = min(dates_valides)
    hier = datetime.now(timezone.utc).date() - timedelta(days=1)
    est_historique = max_date < hier

    url_api = URL_HISTORIQUE if est_historique else URL_LIVE
    http = session or requests.Session()

    # Cache {(lat_r, lon_r): {heure_cle: {modele: bool | None}}}
    cache_scores = {}

    for i in range(0, len(coords_uniques), TAILLE_LOT_OPEN_METEO):
        lot = coords_uniques[i : i + TAILLE_LOT_OPEN_METEO]
        params = {
            "latitude": ",".join(str(c[0]) for c in lot),
            "longitude": ",".join(str(c[1]) for c in lot),
            "hourly": "cape,precipitation",
            "models": ",".join(MODELES_SCORING),
            "timezone": "UTC",
        }
        if est_historique:
            params["start_date"] = min_date.strftime("%Y-%m-%d")
            params["end_date"] = max_date.strftime("%Y-%m-%d")
        else:
            params["forecast_days"] = "2"

        try:
            resp = http.get(url_api, params=params, timeout=TIMEOUT_OPEN_METEO, verify=certifi.where())
            resp.raise_for_status()
            payload = resp.json()
        except Exception as e:
            print(f"   [!] Scoring Open-Meteo lot {i // TAILLE_LOT_OPEN_METEO + 1} ignore ({e})")
            continue

        reponses = payload if isinstance(payload, list) else [payload]
        for coord, item in zip(lot, reponses):
            hourly = item.get("hourly") or {}
            times = hourly.get("time") or []
            par_heure = {}
            for idx_t, t_str in enumerate(times):
                eval_modeles = {}
                for mod in MODELES_SCORING:
                    capes = hourly.get(f"cape_{mod}")
                    precips = hourly.get(f"precipitation_{mod}")
                    cape_val = capes[idx_t] if isinstance(capes, list) and idx_t < len(capes) else None
                    prec_val = precips[idx_t] if isinstance(precips, list) and idx_t < len(precips) else None
                    eval_modeles[mod] = _evaluer_modele(cape_val, prec_val)
                par_heure[t_str] = eval_modeles
            cache_scores[coord] = par_heure

    for cell, heure_cle, coord in toutes_cellules:
        evals = cache_scores.get(coord, {}).get(heure_cle)
        if not evals:
            cell["arome_confirme"] = None
            cell["score_modeles"] = 0
            cell["nb_modeles_eval"] = 0
            cell["confiance"] = None
            continue

        arome_val = evals.get("meteofrance_arome_france")
        valides = [v for v in evals.values() if v is not None]
        nb_eval = len(valides)
        score = sum(1 for v in valides if v)

        if nb_eval == 0:
            confiance = None
        else:
            ratio = score / nb_eval
            if ratio >= 0.75:
                confiance = "elevee"
            elif ratio >= 0.40:
                confiance = "moyenne"
            else:
                confiance = "faible"

        cell["arome_confirme"] = arome_val
        cell["score_modeles"] = score
        cell["nb_modeles_eval"] = nb_eval
        cell["confiance"] = confiance

    return previsions_liste
