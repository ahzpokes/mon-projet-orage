import os
import sys
import bz2
import glob
import json
import warnings
from concurrent.futures import ThreadPoolExecutor
import requests
import numpy as np
import xarray as xr
from datetime import datetime, timedelta, timezone
import certifi
from requests.adapters import HTTPAdapter
from urllib3.util.retry import Retry

from clustering_orages import traiter_previsions_orages
from scoring_cellules import enrichir_confiance_previsions

if hasattr(sys.stdout, "reconfigure"):
    sys.stdout.reconfigure(line_buffering=True)

# Masquer les warnings de cfgrib
warnings.filterwarnings("ignore", message="Ignoring index file")

# --- CONFIGURATION ---
DOSSIER_TMP = "./tmp_icon"
FICHIER_SORTIE = "public/previsions_orages.json"

# Boîte englobante France + pays limitrophes (Angleterre, Belgique, Allemagne, Suisse, Italie)
LAT_MIN, LAT_MAX = 37.0, 55.5
LON_MIN, LON_MAX = -6.5, 18.5

# Cœur du domaine ICON-D2 (~2,2 km, hors couronne NaN de bordure)
D2_LAT_MIN, D2_LAT_MAX = 43.2, 55.5
D2_LON_MIN, D2_LON_MAX = -4.0, 18.5

# Seuils de détection Convective / CB
SEUIL_CAPE_MIN = 500       # J/kg
SEUIL_CIN_MAX = 50         # J/kg (sentinelle DWD -999.9 = pas de parcelle convective)
SEUIL_HTOP_CON_MIN = 2500  # m : convection profonde ICON-EU
SEUIL_DBZ_CMAX_MIN = 35.0  # dBZ : cœur convectif actif ICON-D2

# Échéances à récupérer : 0 à 18h (pas horaire)
ECHEANCES_CIBLES = list(range(0, 19))

TIMEOUT_CHECK = (6, 10)   # (connect, read) pour test d'existence
TIMEOUT_HTTP = (8, 25)    # (connect, read) pour téléchargement GRIB2
MAX_WORKERS_DL = 4


def creer_session() -> requests.Session:
    """Crée une session HTTP avec retries automatiques."""
    session = requests.Session()
    retries = Retry(total=2, backoff_factor=0.5, status_forcelist=[500, 502, 503, 504])
    adapter = HTTPAdapter(max_retries=retries, pool_connections=12, pool_maxsize=12)
    session.mount("https://", adapter)
    return session


def calculer_top_cb_empirique(cape: float) -> int:
    """Estimation empirique du Top CB (FL) à partir de la CAPE."""
    if cape < 500:
        return 0
    elif cape < 1000:
        fl_cape = 250 + ((cape - 500) / 500.0) * 70
    elif cape < 2500:
        fl_cape = 320 + ((cape - 1000) / 1500.0) * 70
    else:
        cape_plafond = min(cape, 4000)
        fl_cape = 390 + ((cape_plafond - 2500) / 1500.0) * 60
    return int(round(fl_cape / 10.0)) * 10


def top_cb_depuis_htop(htop_m: float) -> int:
    """Convertit le sommet convectif du modèle (mètres) en Niveau de Vol, arrondi au FL10."""
    if htop_m <= 0:
        return 0
    fl = (htop_m * 3.28084) / 100.0
    return int(round(fl / 10.0)) * 10


def nettoyer_fichiers_tmp():
    """Supprime les fichiers .grib2 et .idx résiduels."""
    for fichier in glob.glob(f"{DOSSIER_TMP}/*.idx") + glob.glob(f"{DOSSIER_TMP}/*.grib2"):
        try:
            os.remove(fichier)
        except OSError:
            pass


def generer_url(run_dt: datetime, parametre: str, echeance: int, modele: str = "icon-eu") -> str:
    """Construit l'URL exacte vers opendata.dwd.de (API NWP v1) pour ICON-EU ou ICON-D2."""
    run_iso = run_dt.strftime("%Y-%m-%dT%H")
    ech_str = f"PT{echeance:03d}H00M"
    return (
        f"https://opendata.dwd.de/weather/nwp/v1/m/{modele}/p/{parametre.upper()}"
        f"/r/{run_iso}%3A00/s/{ech_str}.grib2"
    )


def _tester_url_200(session: requests.Session, url: str) -> bool:
    try:
        reponse = session.head(url, timeout=TIMEOUT_CHECK, verify=certifi.where())
        if reponse.status_code == 200:
            return True
        if reponse.status_code == 405:
            r2 = session.get(url, stream=True, timeout=TIMEOUT_CHECK, verify=certifi.where())
            code = r2.status_code
            r2.close()
            return code == 200
        return False
    except requests.RequestException:
        return False


def trouver_dernier_run(session: requests.Session, modele: str = "icon-eu") -> datetime | None:
    """Trouve le dernier run COMPLET (vérifie H+18 d'abord, puis repli sur H+0)."""
    maintenant = datetime.now(timezone.utc)
    heure_run = (maintenant.hour // 3) * 3
    run_base = maintenant.replace(hour=heure_run, minute=0, second=0, microsecond=0)
    ech_verif = ECHEANCES_CIBLES[-1]

    print(f">> Recherche du dernier run {modele.upper()} complet (H+{ech_verif})...")
    for ech_cible in (ech_verif, 0):
        run_test = run_base
        for _ in range(8):
            url = generer_url(run_test, "CAPE_ML", ech_cible, modele=modele)
            if _tester_url_200(session, url):
                print(f"   -> Run {modele.upper()} {run_test.strftime('%Y-%m-%d %H')}Z trouvé (H+{ech_cible}) !")
                return run_test
            run_test -= timedelta(hours=3)

    return None


def telecharger_fichier(session: requests.Session, url: str, chemin_dest: str) -> bool:
    """Télécharge un GRIB2 (décompresse si .bz2). True si succès, False si 404/erreur."""
    try:
        reponse = session.get(url, timeout=TIMEOUT_HTTP, verify=certifi.where())
        if reponse.status_code == 404:
            return False
        reponse.raise_for_status()
        contenu = bz2.decompress(reponse.content) if url.endswith(".bz2") else reponse.content
        with open(chemin_dest, "wb") as f:
            f.write(contenu)
        return True
    except requests.RequestException as e:
        print(f"   [!] Erreur téléchargement {url} : {e}")
        return False


def charger_tableau_grib(fichier: str) -> np.ndarray | None:
    """Ouvre un GRIB2 (grille non structurée) et retourne les valeurs 1D."""
    if not fichier or not os.path.exists(fichier):
        return None
    try:
        with xr.open_dataset(fichier, engine="cfgrib") as ds:
            nom_var = list(ds.data_vars)[0]
            return np.asarray(ds[nom_var].values).ravel()
    except Exception as e:
        print(f"   [!] Erreur lecture GRIB2 {fichier} : {e}")
        return None


def charger_coordonnees_modele(session: requests.Session, run_dt: datetime, modele: str) -> tuple | None:
    """Télécharge CLAT et CLON du modèle en parallèle et retourne (lats, lons)."""
    chemin_lat = os.path.join(DOSSIER_TMP, f"clat_{modele}.grib2")
    chemin_lon = os.path.join(DOSSIER_TMP, f"clon_{modele}.grib2")

    for decalage in (0, 3, 6):
        dt_coord = run_dt - timedelta(hours=decalage)
        with ThreadPoolExecutor(max_workers=2) as pool:
            f_lat = pool.submit(telecharger_fichier, session, generer_url(dt_coord, "CLAT", 0, modele), chemin_lat)
            f_lon = pool.submit(telecharger_fichier, session, generer_url(dt_coord, "CLON", 0, modele), chemin_lon)
            ok_lat, ok_lon = f_lat.result(), f_lon.result()
        if ok_lat and ok_lon:
            lats = charger_tableau_grib(chemin_lat)
            lons = charger_tableau_grib(chemin_lon)
            if lats is not None and lons is not None and len(lats) == len(lons):
                return lats, lons
    return None


def extraire_points_eu(
    fichiers: dict,
    masque_zone: np.ndarray,
    lats_zone: np.ndarray,
    lons_zone: np.ndarray,
) -> tuple[list, bool]:
    """Croise CAPE_ML, CIN_ML et HTOP_CON sur la zone ICON-EU.
    Retourne (points, htop_disponible)."""
    cape_brut = charger_tableau_grib(fichiers.get("CAPE_ML"))
    cin_brut = charger_tableau_grib(fichiers.get("CIN_ML"))
    if cape_brut is None or cin_brut is None or len(cape_brut) != len(masque_zone) or len(cin_brut) != len(masque_zone):
        return [], False

    cape = cape_brut[masque_zone]
    cin = cin_brut[masque_zone]

    htop_disponible = fichiers.get("HTOP_CON") is not None
    htop = None
    if htop_disponible:
        htop_brut = charger_tableau_grib(fichiers["HTOP_CON"])
        if htop_brut is None or len(htop_brut) != len(masque_zone):
            htop_disponible = False
            print("   [!] HTOP_CON illisible (ICON-EU), mode dégradé CAPE/CIN.")
        else:
            htop = htop_brut[masque_zone]

    condition_cb = (
        (~np.isnan(cape))
        & (~np.isnan(cin))
        & (cin > -900.0)
        & (cape >= SEUIL_CAPE_MIN)
        & (cin <= SEUIL_CIN_MAX)
    )
    if htop_disponible:
        condition_cb &= (~np.isnan(htop)) & (htop >= SEUIL_HTOP_CON_MIN)

    if not np.any(condition_cb):
        return [], htop_disponible

    lats_sel = np.round(lats_zone[condition_cb], 4)
    lons_sel = np.round(lons_zone[condition_cb], 4)
    capes_sel = cape[condition_cb].astype(int)
    cins_sel = cin[condition_cb].astype(int)
    tops_sel = (
        [top_cb_depuis_htop(float(v)) for v in htop[condition_cb]]
        if htop_disponible
        else [calculer_top_cb_empirique(float(v)) for v in cape[condition_cb]]
    )

    points = [
        {
            "lat": float(la),
            "lon": float(lo),
            "cape": int(ca),
            "cin": int(ci),
            "top_cb": int(tp),
            "modele": "ICON-EU",
            "resolution_km": 7.0,
        }
        for la, lo, ca, ci, tp in zip(lats_sel, lons_sel, capes_sel, cins_sel, tops_sel)
    ]
    return points, htop_disponible


def extraire_points_d2(
    fichiers: dict,
    masque_d2: np.ndarray,
    lats_d2: np.ndarray,
    lons_d2: np.ndarray,
) -> tuple[list, bool]:
    """Croise CAPE_ML, CIN_ML et DBZ_CMAX (>= 35 dBZ) sur ICON-D2 (~2,2 km).
    Retourne (points, dbz_disponible)."""
    cape_brut = charger_tableau_grib(fichiers.get("CAPE_ML"))
    cin_brut = charger_tableau_grib(fichiers.get("CIN_ML"))
    dbz_brut = charger_tableau_grib(fichiers.get("DBZ_CMAX"))
    if (
        cape_brut is None
        or cin_brut is None
        or dbz_brut is None
        or len(cape_brut) != len(masque_d2)
        or len(cin_brut) != len(masque_d2)
        or len(dbz_brut) != len(masque_d2)
    ):
        return [], False

    cape = cape_brut[masque_d2]
    cin = cin_brut[masque_d2]
    dbz = dbz_brut[masque_d2]

    condition_cb = (
        (~np.isnan(cape))
        & (~np.isnan(cin))
        & (~np.isnan(dbz))
        & (cin > -900.0)
        & (cape >= SEUIL_CAPE_MIN)
        & (cin <= SEUIL_CIN_MAX)
        & (dbz >= SEUIL_DBZ_CMAX_MIN)
    )

    if not np.any(condition_cb):
        return [], True

    lats_sel = np.round(lats_d2[condition_cb], 4)
    lons_sel = np.round(lons_d2[condition_cb], 4)
    capes_sel = cape[condition_cb].astype(int)
    cins_sel = cin[condition_cb].astype(int)
    tops_sel = [calculer_top_cb_empirique(float(v)) for v in cape[condition_cb]]

    points = [
        {
            "lat": float(la),
            "lon": float(lo),
            "cape": int(ca),
            "cin": int(ci),
            "top_cb": int(tp),
            "modele": "ICON-D2",
            "resolution_km": 2.2,
        }
        for la, lo, ca, ci, tp in zip(lats_sel, lons_sel, capes_sel, cins_sel, tops_sel)
    ]
    return points, True


def ecrire_json_atomique(sortie: dict, chemin: str):
    """Écrit dans un fichier temporaire puis remplace atomiquement le fichier cible."""
    chemin_tmp = chemin + ".tmp"
    with open(chemin_tmp, "w", encoding="utf-8") as f:
        json.dump(sortie, f, ensure_ascii=False, indent=2)
    os.replace(chemin_tmp, chemin)


def main():
    os.makedirs(DOSSIER_TMP, exist_ok=True)
    os.makedirs(os.path.dirname(FICHIER_SORTIE) or ".", exist_ok=True)
    nettoyer_fichiers_tmp()

    session = creer_session()

    run_eu = trouver_dernier_run(session, "icon-eu")
    if run_eu is None:
        raise Exception("Impossible de trouver un run ICON-EU récent sur les dernières 24h.")

    coords_eu = charger_coordonnees_modele(session, run_eu, "icon-eu")
    if coords_eu is None:
        raise Exception("Impossible de récupérer CLAT/CLON ICON-EU.")
    lats_eu_all, lons_eu_all = coords_eu

    masque_eu_total = (
        (lats_eu_all >= LAT_MIN)
        & (lats_eu_all <= LAT_MAX)
        & (lons_eu_all >= LON_MIN)
        & (lons_eu_all <= LON_MAX)
    )
    masque_dans_d2 = (
        (lats_eu_all >= D2_LAT_MIN)
        & (lats_eu_all <= D2_LAT_MAX)
        & (lons_eu_all >= D2_LON_MIN)
        & (lons_eu_all <= D2_LON_MAX)
    )
    masque_eu_hors_d2 = masque_eu_total & (~masque_dans_d2)

    # ICON-D2 (~2,2 km) en complément haute résolution sur le cœur Europe
    run_d2 = trouver_dernier_run(session, "icon-d2")
    coords_d2 = charger_coordonnees_modele(session, run_d2, "icon-d2") if run_d2 else None
    d2_actif = coords_d2 is not None
    if d2_actif:
        lats_d2_all, lons_d2_all = coords_d2
        masque_d2 = (
            (lats_d2_all >= D2_LAT_MIN)
            & (lats_d2_all <= D2_LAT_MAX)
            & (lons_d2_all >= D2_LON_MIN)
            & (lons_d2_all <= D2_LON_MAX)
        )
        print(f">> Mode hybride ICON-D2 ({int(masque_d2.sum())} pts) + ICON-EU périphérie ({int(masque_eu_hors_d2.sum())} pts)")
    else:
        masque_d2 = None
        print(">> ICON-D2 indisponible : repli complet sur ICON-EU.")

    orages_par_heure = {}
    htop_par_heure = {}
    modeles_par_heure = {}
    pas_horaires_dispos = []
    echeances_manquantes = []

    print(f"\n>> Traitement des {len(ECHEANCES_CIBLES)} échéances ciblées...")

    for ech in ECHEANCES_CIBLES:
        validite_dt = run_eu + timedelta(hours=ech)
        print(f"\n--- Échéance H+{ech} ({validite_dt.strftime('%H:%M')}Z) ---")

        # Préparer les téléchargements D2 + EU en parallèle pour cette échéance
        taches_dl = {}
        ech_d2 = None
        if d2_actif and run_d2 is not None:
            cand_d2 = int(round((validite_dt - run_d2).total_seconds() / 3600.0))
            if 0 <= cand_d2 <= 48:
                ech_d2 = cand_d2

        with ThreadPoolExecutor(max_workers=MAX_WORKERS_DL) as pool:
            if ech_d2 is not None:
                for param in ("CAPE_ML", "CIN_ML", "DBZ_CMAX"):
                    chemin = os.path.join(DOSSIER_TMP, f"d2_{param.lower()}_{ech_d2:03d}.grib2")
                    url = generer_url(run_d2, param, ech_d2, modele="icon-d2")
                    taches_dl[("d2", param)] = (chemin, pool.submit(telecharger_fichier, session, url, chemin))

            for param in ("CAPE_ML", "CIN_ML", "HTOP_CON"):
                chemin = os.path.join(DOSSIER_TMP, f"eu_{param.lower()}_{ech:03d}.grib2")
                url = generer_url(run_eu, param, ech, modele="icon-eu")
                taches_dl[("eu", param)] = (chemin, pool.submit(telecharger_fichier, session, url, chemin))

            fichiers_d2 = {}
            d2_dl_ok = ech_d2 is not None
            if d2_dl_ok:
                for param in ("CAPE_ML", "CIN_ML", "DBZ_CMAX"):
                    chemin, fut = taches_dl[("d2", param)]
                    if fut.result():
                        fichiers_d2[param] = chemin
                    else:
                        d2_dl_ok = False

            fichiers_eu = {}
            eu_fatal = False
            for param in ("CAPE_ML", "CIN_ML", "HTOP_CON"):
                chemin, fut = taches_dl[("eu", param)]
                if fut.result():
                    fichiers_eu[param] = chemin
                elif param == "HTOP_CON":
                    fichiers_eu[param] = None
                else:
                    eu_fatal = True

        points_d2 = []
        d2_ok_heure = False
        if d2_dl_ok:
            points_d2, d2_ok_heure = extraire_points_d2(
                fichiers_d2,
                masque_d2,
                lats_d2_all[masque_d2],
                lons_d2_all[masque_d2],
            )

        if eu_fatal and not d2_ok_heure:
            print(f"   [!] Échéance H+{ech} indisponible sur ICON-EU et ICON-D2.")
            echeances_manquantes.append(ech)
            continue

        points_eu = []
        eu_htop_ok = True
        if not eu_fatal:
            masque_cible_eu = masque_eu_hors_d2 if d2_ok_heure else masque_eu_total
            points_eu, eu_htop_ok = extraire_points_eu(
                fichiers_eu,
                masque_cible_eu,
                lats_eu_all[masque_cible_eu],
                lons_eu_all[masque_cible_eu],
            )

        points_orages = points_d2 + points_eu
        modeles_heure = []
        if d2_ok_heure:
            modeles_heure.append("ICON-D2")
        if not eu_fatal:
            modeles_heure.append("ICON-EU")

        htop_ok_heure = eu_htop_ok if not eu_fatal else d2_ok_heure
        print(
            f"   -> {len(points_orages)} points CB "
            f"(D2: {len(points_d2)}, EU: {len(points_eu)}) | déclencheur={htop_ok_heure}"
        )

        if len(points_orages) > 0:
            orages_par_heure[ech] = points_orages
            htop_par_heure[ech] = htop_ok_heure
            modeles_par_heure[ech] = modeles_heure
            pas_horaires_dispos.append(ech)

    nettoyer_fichiers_tmp()

    if echeances_manquantes:
        print(f"\n>> Échéances manquantes : {echeances_manquantes}")

    print("\n>> Structuration avec clustering des cellules et suivi par advection...")
    cellules_par_heure = traiter_previsions_orages(orages_par_heure)

    previsions_liste = []
    for h in pas_horaires_dispos:
        validite = run_eu + timedelta(hours=h)
        previsions_liste.append({
            "heure": h,
            "validite_utc": validite.strftime("%Y-%m-%dT%H:%M:%SZ"),
            "htop_disponible": htop_par_heure.get(h, True),
            "modeles": modeles_par_heure.get(h, ["ICON-EU"]),
            "points": orages_par_heure.get(h, []),
            "cellules": cellules_par_heure.get(h, []),
        })

    print("\n>> Calcul de la confiance multi-modèles (AROME/ICON-D2/ARPEGE/ECMWF)...")
    try:
        enrichir_confiance_previsions(previsions_liste, session=session)
    except Exception as e:
        print(f"   [!] Scoring multi-modèles ignoré : {e}")

    source_label = "ICON-D2 + ICON-EU (DWD v1)" if d2_actif else "ICON-EU (DWD v1)"
    sortie = {
        "genere_le": datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ"),
        "heure_reference": run_eu.strftime("%Y-%m-%dT%H:%M:%SZ"),
        "run_modele": f"{run_eu.hour:02d}Z",
        "run_d2": f"{run_d2.hour:02d}Z" if run_d2 else None,
        "timezone": "UTC",
        "pas_horaires": pas_horaires_dispos,
        "echeances_manquantes": echeances_manquantes,
        "previsions": previsions_liste,
        "source": source_label,
    }

    ecrire_json_atomique(sortie, FICHIER_SORTIE)
    print(f"\n>> Fichier généré avec succès : {FICHIER_SORTIE}")


if __name__ == "__main__":
    main()
