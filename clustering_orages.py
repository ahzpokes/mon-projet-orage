# -*- coding: utf-8 -*-
"""
clustering_orages.py
Module complementaire a generer_meteo.py.

Regroupe les points de convection detectes (CAPE/CIN/HTOP_CON) en cellules/amas
orageux, sur le modele des produits operationnels ATC (TCF de la FAA, Cross Border
Forecast d'EUROCONTROL) : polygone de cellule + classe de sommet (FL) + classe de
couverture (eparse/moyenne/forte) + tendance d'evolution entre echeances.

Ce module ne modifie pas generer_meteo.py : il s'importe et se branche en sortie
de la fonction extraire_points_orages(), juste avant l'ecriture du JSON final.

A placer a la racine du projet, a cote de generer_meteo.py (import simple,
pas de package).

Dependances : numpy, scikit-learn, shapely, pyproj
    pip install scikit-learn shapely pyproj
"""

import numpy as np
from sklearn.cluster import DBSCAN
from shapely.geometry import MultiPoint, Point, Polygon, mapping, shape
import pyproj
from functools import partial
from shapely.ops import transform

# --- CONFIGURATION ---

# Distance max (km) entre deux points pour les considerer comme faisant partie
# de la meme cellule/amas orageux. A ajuster selon la resolution ICON-EU (~7 km).
EPS_CLUSTERING_KM = 25.0

# Nombre minimal de points voisins pour former un amas (sinon = cellule isolee)
MIN_SAMPLES_CLUSTERING = 2

# Rayon (km) attribue a une cellule isolee (un seul point, pas d'amas voisin)
RAYON_CELLULE_ISOLEE_KM = 12.0

# Resolution approximative de la grille native ICON-EU (km), utilisee pour
# estimer la surface "reellement convective" representee par chaque point.
RESOLUTION_GRILLE_KM = 7.0

# Seuils de classification de couverture, alignes sur le produit TCF (FAA)
SEUIL_COUVERTURE_EPARSE = 40.0   # < 40 %  -> eparse
SEUIL_COUVERTURE_FORTE = 75.0    # >= 75 % -> forte (sinon moyenne)

# Seuils de classification du sommet convectif (FL), alignes sur le produit TCF
BORNES_FL = [290, 340, 390]

# Seuil d'IOU (intersection/union) minimal pour apparier un cluster a l'echeance
# precedente et calculer une tendance d'evolution
SEUIL_IOU_APPARIEMENT = 0.10

# Seuils d'intensification/affaiblissement utilises en complement de l'aire,
# pour capter l'evolution des cellules isolees (rayon tampon fixe, donc leur
# aire geometrique ne varie jamais) via leur intensite physique (CAPE, sommet).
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
    """Retourne une fonction de projection azimutale equidistante centree sur
    le centroide du cluster, pour calculer des surfaces en km2 sans distorsion
    significative a l'echelle d'une cellule orageuse."""
    proj_locale = pyproj.Proj(proj="aeqd", lat_0=lat_centre, lon_0=lon_centre,
                               datum="WGS84", units="m")
    proj_wgs84 = pyproj.Proj(proj="latlong", datum="WGS84")
    transformer = pyproj.Transformer.from_proj(proj_wgs84, proj_locale, always_xy=True)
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


def construire_polygone_cluster(points_cluster: list) -> tuple:
    """Construit le polygone (enveloppe convexe lissée) d'un amas de points, ou un
    cercle tampon pour une cellule isolee (1 seul point, ou points quasi
    alignes pour lesquels l'enveloppe convexe est degeneree).
    Retourne (polygone_shapely_wgs84, lat_centre, lon_centre)."""
    lats = [p["lat"] for p in points_cluster]
    lons = [p["lon"] for p in points_cluster]
    lat_centre = float(np.mean(lats))
    lon_centre = float(np.mean(lons))

    if len(points_cluster) >= 3:
        multipoint = MultiPoint([(p["lon"], p["lat"]) for p in points_cluster])
        hull = multipoint.convex_hull
        # Seuil de degenerescence : points quasi alignes -> aire ~0 malgre geom_type "Polygon"
        if hull.geom_type == "Polygon" and hull.area > 1e-8:
            return _lisser_polygone_chaikin(hull, iterations=2), lat_centre, lon_centre

    # Cellule isolee (ou points colineaires) : cercle tampon autour du centroide
    reprojeter_inverse = partial(
        pyproj.Transformer.from_proj(
            pyproj.Proj(proj="aeqd", lat_0=lat_centre, lon_0=lon_centre, datum="WGS84", units="m"),
            pyproj.Proj(proj="latlong", datum="WGS84"),
            always_xy=True,
        ).transform
    )
    centre_projete = Point(0, 0)
    cercle_projete = centre_projete.buffer(RAYON_CELLULE_ISOLEE_KM * 1000)
    cercle_wgs84 = transform(reprojeter_inverse, cercle_projete)
    return cercle_wgs84, lat_centre, lon_centre


def calculer_aire_km2(polygone, lat_centre: float, lon_centre: float) -> float:
    """Calcule l'aire d'un polygone WGS84 en km2, via projection locale."""
    projeter = _projection_locale(lat_centre, lon_centre)
    polygone_projete = transform(projeter, polygone)
    return polygone_projete.area / 1e6  # m2 -> km2


# --- CLUSTERING PRINCIPAL ---

def clusteriser_points(points: list, eps_km: float = EPS_CLUSTERING_KM,
                        min_samples: int = MIN_SAMPLES_CLUSTERING) -> dict:
    """Regroupe les points detectes en amas spatiaux via DBSCAN (distance
    haversine). Retourne un dict {id_cluster: [points]}, les points isoles
    (bruit DBSCAN) formant chacun leur propre cluster a 1 point."""
    if not points:
        return {}

    coords_rad = np.radians([[p["lat"], p["lon"]] for p in points])
    eps_rad = eps_km / KM_PAR_RADIAN

    if len(points) == 1:
        return {0: points}

    db = DBSCAN(eps=eps_rad, min_samples=min_samples, metric="haversine").fit(coords_rad)
    labels = db.labels_

    clusters = {}
    prochain_id_bruit = max(labels) + 1 if max(labels) >= 0 else 0
    for point, label in zip(points, labels):
        if label == -1:
            # Point isole : cluster dedie
            clusters[prochain_id_bruit] = [point]
            prochain_id_bruit += 1
        else:
            clusters.setdefault(int(label), []).append(point)

    return clusters


def analyser_cellules_horaire(points: list, echeance: int) -> list:
    """Transforme la liste de points bruts d'une echeance en liste de cellules
    orageuses structurees (polygone, sommet FL classe, couverture classee).
    C'est la fonction a appeler a la place d'un simple stockage de points."""
    clusters = clusteriser_points(points)
    cellules = []

    for id_cluster, points_cluster in clusters.items():
        polygone, lat_centre, lon_centre = construire_polygone_cluster(points_cluster)
        aire_km2 = calculer_aire_km2(polygone, lat_centre, lon_centre)

        surface_points_km2 = len(points_cluster) * (RESOLUTION_GRILLE_KM ** 2)
        couverture_pct = min(100.0, (surface_points_km2 / aire_km2) * 100.0) if aire_km2 > 0 else 100.0

        top_cb_max = max(p["top_cb"] for p in points_cluster)
        cape_max = max(p["cape"] for p in points_cluster)
        cin_min = min(p["cin"] for p in points_cluster)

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
            "polygone_geojson": mapping(polygone),
            "tendance": "nouveau",  # ecrase par suivre_evolution() si echeance precedente dispo
        })

    return cellules


# --- SUIVI TEMPOREL (tendance) ---

def _iou_cellules(cellule_a: dict, cellule_b: dict) -> float:
    """Intersection over Union entre deux polygones de cellules (dicts GeoJSON)."""
    poly_a = shape(cellule_a["polygone_geojson"])
    poly_b = shape(cellule_b["polygone_geojson"])
    if not poly_a.intersects(poly_b):
        return 0.0
    inter = poly_a.intersection(poly_b).area
    union = poly_a.union(poly_b).area
    return inter / union if union > 0 else 0.0


def suivre_evolution(cellules_precedentes: list, cellules_actuelles: list) -> list:
    """Compare les cellules d'une echeance a celles de l'echeance precedente et
    tague chaque cellule actuelle : nouveau / en_developpement / stable /
    en_dissipation.

    Le critere combine trois signaux (le plus fort l'emporte) :
    - variation de l'aire du polygone (pertinent pour les amas multi-points) ;
    - variation du CAPE max (pertinent meme pour une cellule isolee a rayon fixe) ;
    - variation du sommet convectif max (idem, signal d'intensification directe).
    """
    if not cellules_precedentes:
        return cellules_actuelles

    for cellule in cellules_actuelles:
        meilleur_iou = 0.0
        meilleure_correspondance = None
        for cellule_prec in cellules_precedentes:
            iou = _iou_cellules(cellule, cellule_prec)
            if iou > meilleur_iou:
                meilleur_iou = iou
                meilleure_correspondance = cellule_prec

        if meilleur_iou < SEUIL_IOU_APPARIEMENT or meilleure_correspondance is None:
            cellule["tendance"] = "nouveau"
            continue

        variation_aire = (cellule["aire_km2"] - meilleure_correspondance["aire_km2"]) / \
                          max(meilleure_correspondance["aire_km2"], 1.0)
        variation_cape = (cellule["cape_max"] - meilleure_correspondance["cape_max"]) / \
                          max(meilleure_correspondance["cape_max"], 1.0)
        variation_sommet = cellule["top_cb_fl_max"] - meilleure_correspondance["top_cb_fl_max"]

        se_developpe = (variation_aire > SEUIL_VARIATION_AIRE or
                         variation_cape > SEUIL_VARIATION_CAPE or
                         variation_sommet > SEUIL_VARIATION_SOMMET_FL)
        se_dissipe = (variation_aire < -SEUIL_VARIATION_AIRE or
                      variation_cape < -SEUIL_VARIATION_CAPE or
                      variation_sommet < -SEUIL_VARIATION_SOMMET_FL)

        if se_developpe and not se_dissipe:
            cellule["tendance"] = "en_developpement"
        elif se_dissipe and not se_developpe:
            cellule["tendance"] = "en_dissipation"
        else:
            cellule["tendance"] = "stable"

    return cellules_actuelles


# --- FONCTION D'ORCHESTRATION (point d'entree appele depuis generer_meteo.py) ---

def traiter_previsions_orages(orages_par_heure: dict) -> dict:
    """Prend le dict {echeance: [points bruts]} produit par generer_meteo.py
    et retourne {echeance: [cellules structurees]} avec tendance d'evolution
    calculee d'echeance en echeance (dans l'ordre croissant)."""
    echeances_triees = sorted(orages_par_heure.keys())
    cellules_par_heure = {}
    cellules_precedentes = []
    ech_precedente = None

    for ech in echeances_triees:
        cellules = analyser_cellules_horaire(orages_par_heure[ech], ech)
        # Ne pas comparer deux échéances séparées par un trou > 2h (évite de fausser l'IoU)
        refs = cellules_precedentes if (ech_precedente is not None and ech - ech_precedente <= 2) else []
        cellules = suivre_evolution(refs, cellules)
        cellules_par_heure[ech] = cellules
        cellules_precedentes = cellules
        ech_precedente = ech

    return cellules_par_heure
