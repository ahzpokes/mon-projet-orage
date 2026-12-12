# -*- coding: utf-8 -*-
"""
clustering_orages.py
Module complementaire a generer_meteo.py.

Regroupe les points de convection detectes (CAPE/CIN/HTOP_CON ou DBZ_CMAX) en
cellules/amas orageux, sur le modele des produits operationnels ATC (TCF de la FAA,
Cross Border Forecast d'EUROCONTROL) : polygone de cellule + classe de sommet (FL) +
classe de couverture (eparse/moyenne/forte) + tendance d'evolution avec suivi par advection.
"""

import math
from functools import partial

import numpy as np
import pyproj
import shapely
from shapely.geometry import MultiPoint, Polygon, mapping, shape
from shapely.ops import transform
from sklearn.cluster import DBSCAN

# --- CONFIGURATION ---

# Distance max (km) entre deux points pour les considerer dans le meme amas
EPS_CLUSTERING_KM = 25.0

# Nombre minimal de points voisins pour former un amas (sinon = cellule isolee)
MIN_SAMPLES_CLUSTERING = 2

# Rayon tampon (km) pour les cellules isolees ou lineaires (2 points / colineaires)
RAYON_CELLULE_ISOLEE_KM = 12.0
RAYON_CELLULE_ISOLEE_D2_KM = 8.0

# Resolution nominale ICON-EU par defaut si non renseignee sur le point
RESOLUTION_GRILLE_KM = 7.0

# Seuils de classification de couverture, alignes sur le produit TCF (FAA)
SEUIL_COUVERTURE_EPARSE = 40.0   # < 40 %  -> eparse
SEUIL_COUVERTURE_FORTE = 75.0    # >= 75 % -> forte (sinon moyenne)

# Seuils de classification du sommet convectif (FL), alignes sur le produit TCF
BORNES_FL = [290, 340, 390]

# Appariement temporel (IoU + advection)
SEUIL_IOU_APPARIEMENT = 0.10
SEUIL_VITESSE_MAX_KMH = 75.0     # vitesse max de deplacement d'une cellule sur 1h

# Seuils d'intensification/affaiblissement
SEUIL_VARIATION_AIRE = 0.20      # +/- 20 % de surface
SEUIL_VARIATION_CAPE = 0.20      # +/- 20 % de CAPE max
SEUIL_VARIATION_SOMMET_FL = 20   # +/- FL20 (~2000 ft) de sommet convectif

KM_PAR_RADIAN = 6371.0088


# --- CLASSIFICATION ---

def classer_sommet_fl(top_cb_fl: float) -> str:
    """Classe le sommet convectif (FL) en paliers type TCF."""
    if top_cb_fl < BORNES_FL[0]:
        return f"<FL{BORNES_FL[0]}"
    elif top_cb_fl < BORNES_FL[1]:
        return f"FL{BORNES_FL[0]}-{BORNES_FL[1]}"
    elif top_cb_fl < BORNES_FL[2]:
        return f"FL{BORNES_FL[1]}-{BORNES_FL[2]}"
    else:
        return f"FL{BORNES_FL[2]}+"


def classer_couverture(pourcentage: float) -> str:
    """Classe le taux de couverture convective en eparse/moyenne/forte."""
    if pourcentage < SEUIL_COUVERTURE_EPARSE:
        return "eparse"
    elif pourcentage < SEUIL_COUVERTURE_FORTE:
        return "moyenne"
    else:
        return "forte"


# --- GEOMETRIE ---

def _projection_locale(lat_centre: float, lon_centre: float):
    """Retourne une projection azimutale equidistante centree sur le cluster."""
    proj_locale = pyproj.Proj(
        proj="aeqd", lat_0=lat_centre, lon_0=lon_centre, datum="WGS84", units="m"
    )
    proj_wgs84 = pyproj.Proj(proj="latlong", datum="WGS84")
    transformer = pyproj.Transformer.from_proj(proj_wgs84, proj_locale, always_xy=True)
    return partial(transformer.transform)


def _projection_inverse_locale(lat_centre: float, lon_centre: float):
    """Retourne la transformation inverse (metres locaux -> WGS84)."""
    proj_locale = pyproj.Proj(
        proj="aeqd", lat_0=lat_centre, lon_0=lon_centre, datum="WGS84", units="m"
    )
    proj_wgs84 = pyproj.Proj(proj="latlong", datum="WGS84")
    transformer = pyproj.Transformer.from_proj(proj_locale, proj_wgs84, always_xy=True)
    return partial(transformer.transform)


def _lisser_polygone_chaikin(polygone: Polygon, iterations: int = 2) -> Polygon:
    """Lisse les sommets d'un polygone via l'algorithme de Chaikin pour un rendu organique."""
    coords = list(polygone.exterior.coords)
    if len(coords) < 4:
        return polygone

    pts = coords[:-1]
    for _ in range(iterations):
        suivant = []
        n = len(pts)
        for i in range(n):
            p0 = pts[i]
            p1 = pts[(i + 1) % n]
            suivant.append((0.75 * p0[0] + 0.25 * p1[0], 0.75 * p0[1] + 0.25 * p1[1]))
            suivant.append((0.25 * p0[0] + 0.75 * p1[0], 0.25 * p0[1] + 0.75 * p1[1]))
        pts = suivant

    lisse = Polygon(pts)
    if lisse.is_valid and not lisse.is_empty and lisse.area > 0:
        return lisse
    return polygone


def _enveloppe_avec_concavite(multipoint: MultiPoint) -> Polygon:
    """Utilise concave_hull (>= 6 pts) pour coller aux lignes de grains, sinon convex_hull."""
    hull = multipoint.convex_hull
    if len(multipoint.geoms) >= 6 and hasattr(shapely, "concave_hull"):
        try:
            concave = shapely.concave_hull(multipoint, ratio=0.35)
            if concave.geom_type == "Polygon" and concave.is_valid and concave.area > 1e-8:
                return concave
        except Exception:
            pass
    return hull


def construire_polygone_cluster(points_cluster: list) -> tuple:
    """Construit le polygone d'un amas de points :
    - >= 3 points non colineaires : enveloppe concave/convexe lissee (Chaikin)
    - 1 point, 2 points ou points colineaires : capsule/cercle tampon englobant tous les points.
    Retourne (polygone_shapely_wgs84, lat_centre, lon_centre)."""
    lats = [p["lat"] for p in points_cluster]
    lons = [p["lon"] for p in points_cluster]
    lat_centre = float(np.mean(lats))
    lon_centre = float(np.mean(lons))

    res_moy = float(np.mean([p.get("resolution_km", RESOLUTION_GRILLE_KM) for p in points_cluster]))
    rayon_tampon_km = RAYON_CELLULE_ISOLEE_D2_KM if res_moy < 4.0 else RAYON_CELLULE_ISOLEE_KM

    if len(points_cluster) >= 3:
        multipoint = MultiPoint([(p["lon"], p["lat"]) for p in points_cluster])
        hull = _enveloppe_avec_concavite(multipoint)
        if hull.geom_type == "Polygon" and hull.area > 1e-8:
            return _lisser_polygone_chaikin(hull, iterations=2), lat_centre, lon_centre

    # 1 point, 2 points ou points colineaires : capsule tampon englobant tous les points
    projeter = _projection_locale(lat_centre, lon_centre)
    reprojeter = _projection_inverse_locale(lat_centre, lon_centre)
    multipoint_wgs84 = MultiPoint([(p["lon"], p["lat"]) for p in points_cluster])
    geom_projetee = transform(projeter, multipoint_wgs84).convex_hull
    capsule_projetee = geom_projetee.buffer(rayon_tampon_km * 1000.0)
    capsule_wgs84 = transform(reprojeter, capsule_projetee)
    return capsule_wgs84, lat_centre, lon_centre


def calculer_aire_km2(polygone, lat_centre: float, lon_centre: float) -> float:
    """Calcule l'aire d'un polygone WGS84 en km2, via projection locale."""
    projeter = _projection_locale(lat_centre, lon_centre)
    polygone_projete = transform(projeter, polygone)
    return polygone_projete.area / 1e6  # m2 -> km2


def _distance_et_cap_km(lat1: float, lon1: float, lat2: float, lon2: float) -> tuple:
    """Distance Haversine (km) et cap (degres 0-359) de (lat1, lon1) vers (lat2, lon2)."""
    phi1, phi2 = math.radians(lat1), math.radians(lat2)
    dphi = math.radians(lat2 - lat1)
    dl = math.radians(lon2 - lon1)
    a = math.sin(dphi / 2) ** 2 + math.cos(phi1) * math.cos(phi2) * math.sin(dl / 2) ** 2
    dist_km = 2 * KM_PAR_RADIAN * math.asin(min(1.0, math.sqrt(a)))

    y = math.sin(dl) * math.cos(phi2)
    x = math.cos(phi1) * math.sin(phi2) - math.sin(phi1) * math.cos(phi2) * math.cos(dl)
    cap = (math.degrees(math.atan2(y, x)) + 360.0) % 360.0
    return dist_km, cap


# --- CLUSTERING PRINCIPAL ---

def clusteriser_points(points: list, eps_km: float = EPS_CLUSTERING_KM,
                        min_samples: int = MIN_SAMPLES_CLUSTERING) -> dict:
    """Regroupe les points detectes en amas spatiaux via DBSCAN (distance haversine)."""
    if not points:
        return {}

    if len(points) == 1:
        return {0: points}

    coords_rad = np.radians([[p["lat"], p["lon"]] for p in points])
    eps_rad = eps_km / KM_PAR_RADIAN

    db = DBSCAN(eps=eps_rad, min_samples=min_samples, metric="haversine").fit(coords_rad)
    labels = db.labels_

    clusters = {}
    prochain_id_bruit = max(labels) + 1 if max(labels) >= 0 else 0
    for point, label in zip(points, labels):
        if label == -1:
            clusters[prochain_id_bruit] = [point]
            prochain_id_bruit += 1
        else:
            clusters.setdefault(int(label), []).append(point)

    return clusters


def analyser_cellules_horaire(points: list, echeance: int) -> list:
    """Transforme les points bruts d'une echeance en cellules orageuses structurees."""
    clusters = clusteriser_points(points)
    cellules = []

    for id_cluster, points_cluster in clusters.items():
        polygone, lat_centre, lon_centre = construire_polygone_cluster(points_cluster)
        aire_km2 = calculer_aire_km2(polygone, lat_centre, lon_centre)

        surface_points_km2 = sum(
            float(p.get("resolution_km", RESOLUTION_GRILLE_KM)) ** 2 for p in points_cluster
        )
        couverture_pct = (
            min(100.0, (surface_points_km2 / aire_km2) * 100.0) if aire_km2 > 0 else 100.0
        )

        top_cb_max = max(p["top_cb"] for p in points_cluster)
        cape_max = max(p["cape"] for p in points_cluster)
        cin_min = min(p["cin"] for p in points_cluster)
        modeles_pts = sorted({p.get("modele", "ICON-EU") for p in points_cluster})

        cellules.append({
            "id": f"H{echeance}_C{id_cluster}",
            "echeance": echeance,
            "lat_centre": round(lat_centre, 4),
            "lon_centre": round(lon_centre, 4),
            "nb_points": len(points_cluster),
            "cape_max": int(cape_max),
            "cin_min": int(cin_min),
            "top_cb_fl_max": int(top_cb_max),
            "classe_sommet": classer_sommet_fl(top_cb_max),
            "aire_km2": round(aire_km2, 1),
            "couverture_pct": round(couverture_pct, 1),
            "classe_couverture": classer_couverture(couverture_pct),
            "modeles": modeles_pts,
            "polygone_geojson": mapping(polygone),
            "tendance": "nouveau",
            "vitesse_kmh": None,
            "cap_deg": None,
        })

    return cellules


# --- SUIVI TEMPOREL PAR ADVECTION ---

def _iou_cellules(cellule_a: dict, cellule_b: dict) -> float:
    """Intersection over Union entre deux polygones de cellules (dicts GeoJSON)."""
    poly_a = shape(cellule_a["polygone_geojson"])
    poly_b = shape(cellule_b["polygone_geojson"])
    if not poly_a.intersects(poly_b):
        return 0.0
    inter = poly_a.intersection(poly_b).area
    union = poly_a.union(poly_b).area
    return inter / union if union > 0 else 0.0


def suivre_evolution(
    cellules_precedentes: list,
    cellules_actuelles: list,
    delta_heures: int = 1,
) -> list:
    """Apparie les cellules entre t et t-1 par IoU puis par advection (distance max
    75 km/h), afin d'eviter les faux 'nouveau' sur les cellules mobiles."""
    if not cellules_precedentes or delta_heures <= 0:
        return cellules_actuelles

    dist_max_km = SEUIL_VITESSE_MAX_KMH * delta_heures

    # Passe 1 : appariements directs par IoU pour estimer le flux moyen d'advection
    correspondances_iou = {}
    vecteurs_dlat = []
    vecteurs_dlon = []
    for idx, cellule in enumerate(cellules_actuelles):
        meilleur_iou = 0.0
        meilleure_prec = None
        for cellule_prec in cellules_precedentes:
            iou = _iou_cellules(cellule, cellule_prec)
            if iou > meilleur_iou:
                meilleur_iou = iou
                meilleure_prec = cellule_prec
        if meilleur_iou >= SEUIL_IOU_APPARIEMENT and meilleure_prec is not None:
            correspondances_iou[idx] = meilleure_prec
            vecteurs_dlat.append(cellule["lat_centre"] - meilleure_prec["lat_centre"])
            vecteurs_dlon.append(cellule["lon_centre"] - meilleure_prec["lon_centre"])

    dlat_moy = float(np.mean(vecteurs_dlat)) if vecteurs_dlat else 0.0
    dlon_moy = float(np.mean(vecteurs_dlon)) if vecteurs_dlon else 0.0

    # Passe 2 : classement + appariement par advection pour les cellules mobiles sans IoU
    for idx, cellule in enumerate(cellules_actuelles):
        meilleure_correspondance = correspondances_iou.get(idx)

        if meilleure_correspondance is None:
            dist_min = dist_max_km
            for cellule_prec in cellules_precedentes:
                dist_reelle, _ = _distance_et_cap_km(
                    cellule_prec["lat_centre"],
                    cellule_prec["lon_centre"],
                    cellule["lat_centre"],
                    cellule["lon_centre"],
                )
                if dist_reelle > dist_max_km:
                    continue
                # Prioriser les cellules alignees avec le flux d'advection estime
                dist_adv, _ = _distance_et_cap_km(
                    cellule_prec["lat_centre"] + dlat_moy,
                    cellule_prec["lon_centre"] + dlon_moy,
                    cellule["lat_centre"],
                    cellule["lon_centre"],
                )
                score_dist = dist_adv if vecteurs_dlat else dist_reelle
                if score_dist < dist_min:
                    dist_min = score_dist
                    meilleure_correspondance = cellule_prec

        if meilleure_correspondance is None:
            cellule["tendance"] = "nouveau"
            continue

        dist_km, cap_deg = _distance_et_cap_km(
            meilleure_correspondance["lat_centre"],
            meilleure_correspondance["lon_centre"],
            cellule["lat_centre"],
            cellule["lon_centre"],
        )
        cellule["vitesse_kmh"] = int(round(dist_km / delta_heures))
        cellule["cap_deg"] = int(round(cap_deg)) % 360

        variation_aire = (cellule["aire_km2"] - meilleure_correspondance["aire_km2"]) / max(
            meilleure_correspondance["aire_km2"], 1.0
        )
        variation_cape = (cellule["cape_max"] - meilleure_correspondance["cape_max"]) / max(
            meilleure_correspondance["cape_max"], 1.0
        )
        variation_sommet = cellule["top_cb_fl_max"] - meilleure_correspondance["top_cb_fl_max"]

        se_developpe = (
            variation_aire > SEUIL_VARIATION_AIRE
            or variation_cape > SEUIL_VARIATION_CAPE
            or variation_sommet >= SEUIL_VARIATION_SOMMET_FL
        )
        se_dissipe = (
            variation_aire < -SEUIL_VARIATION_AIRE
            or variation_cape < -SEUIL_VARIATION_CAPE
            or variation_sommet <= -SEUIL_VARIATION_SOMMET_FL
        )

        if se_developpe and not se_dissipe:
            cellule["tendance"] = "en_developpement"
        elif se_dissipe and not se_developpe:
            cellule["tendance"] = "en_dissipation"
        elif variation_sommet >= SEUIL_VARIATION_SOMMET_FL:
            cellule["tendance"] = "en_developpement"
        elif variation_sommet <= -SEUIL_VARIATION_SOMMET_FL:
            cellule["tendance"] = "en_dissipation"
        else:
            cellule["tendance"] = "stable"

    return cellules_actuelles


# --- FONCTION D'ORCHESTRATION ---

def traiter_previsions_orages(orages_par_heure: dict) -> dict:
    """Prend {echeance: [points bruts]} et retourne {echeance: [cellules structurees]}
    avec tendance et vecteur de deplacement calcules d'echeance en echeance."""
    echeances_triees = sorted(orages_par_heure.keys())
    cellules_par_heure = {}
    cellules_precedentes = []
    ech_precedente = None

    for ech in echeances_triees:
        cellules = analyser_cellules_horaire(orages_par_heure[ech], ech)
        if ech_precedente is not None and (ech - ech_precedente) <= 2:
            cellules = suivre_evolution(
                cellules_precedentes, cellules, delta_heures=ech - ech_precedente
            )
        cellules_par_heure[ech] = cellules
        cellules_precedentes = cellules
        ech_precedente = ech

    return cellules_par_heure
