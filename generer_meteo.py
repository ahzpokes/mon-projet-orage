import os
import bz2
import glob
import json
import warnings
import requests
import numpy as np
import xarray as xr
from datetime import datetime, timedelta, timezone
import certifi
from requests.adapters import HTTPAdapter
from urllib3.util.retry import Retry

from clustering_orages import traiter_previsions_orages

# Masquer les warnings de cfgrib
warnings.filterwarnings("ignore", message="Ignoring index file")

# --- CONFIGURATION ---
DOSSIER_TMP = "./tmp_icon"
FICHIER_SORTIE = "public/previsions_orages.json"

# Boîte englobante France + pays limitrophes (Angleterre, Belgique, Allemagne, Suisse, Italie)
LAT_MIN, LAT_MAX = 37.0, 55.5
LON_MIN, LON_MAX = -6.5, 18.5

# Seuils de détection Convective / CB
SEUIL_CAPE_MIN = 500      # J/kg
SEUIL_CIN_MAX = 50        # J/kg (CIN ICON : positif, sentinelle -999.9 = pas de parcelle convective)
SEUIL_HTOP_CON_MIN = 2500 # m : convection profonde uniquement (élimine la convection peu profonde)

# Échéances à récupérer : 0 à 18h (pas horaire)
ECHEANCES_CIBLES = list(range(0, 19))  # [0, 1, 2, ..., 18]

# Paramètres GRIB à télécharger.
PARAMETRES = ["CAPE_ML", "CIN_ML", "HTOP_CON"]

TIMEOUT_HTTP = 60  # secondes


def creer_session() -> requests.Session:
    """Crée une session HTTP avec retries automatiques."""
    session = requests.Session()
    retries = Retry(total=3, backoff_factor=1, status_forcelist=[500, 502, 503, 504])
    session.mount("https://", HTTPAdapter(max_retries=retries))
    return session


def calculer_top_cb_empirique(cape: float) -> int:
    """Estimation empirique du Top CB (FL) à partir de la CAPE.
    Utilisée en SECOURS uniquement si HTOP_CON est indisponible pour une échéance."""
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
    fl = (htop_m * 3.28084) / 100.0  # m -> ft -> FL
    return int(round(fl / 10.0)) * 10


def nettoyer_fichiers_tmp():
    """Supprime les fichiers .grib2 et .idx résiduels."""
    for fichier in glob.glob(f"{DOSSIER_TMP}/*.idx") + glob.glob(f"{DOSSIER_TMP}/*.grib2"):
        try:
            os.remove(fichier)
        except OSError:
            pass


def generer_url(run_dt: datetime, parametre: str, echeance: int) -> str:
    """Construit l'URL exacte vers opendata.dwd.de (API NWP v1) pour ICON-EU."""
    run_iso = run_dt.strftime("%Y-%m-%dT%H")
    ech_str = f"PT{echeance:03d}H00M"
    return (
        f"https://opendata.dwd.de/weather/nwp/v1/m/icon-eu/p/{parametre.upper()}"
        f"/r/{run_iso}%3A00/s/{ech_str}.grib2"
    )


def trouver_dernier_run(session: requests.Session) -> datetime:
    """Trouve le dernier run ICON-EU publié (cycles toutes les 3h)."""
    maintenant = datetime.now(timezone.utc)
    heure_run = (maintenant.hour // 3) * 3
    run_test = maintenant.replace(hour=heure_run, minute=0, second=0, microsecond=0)

    print(">> Recherche du dernier run ICON-EU disponible...")

    for _ in range(8):
        url = generer_url(run_test, "CAPE_ML", 0)
        print(f"   Test du run {run_test.strftime('%Y-%m-%d %H')}Z...")
        try:
            reponse = session.get(url, stream=True, timeout=TIMEOUT_HTTP, verify=certifi.where())
            code = reponse.status_code
            reponse.close()
            if code == 200:
                print(f"   -> Run {run_test.strftime('%Y-%m-%d %H')}Z trouvé !")
                return run_test
        except requests.RequestException:
            pass
        run_test -= timedelta(hours=3)

    raise Exception("Impossible de trouver un run récent sur les dernières 24h.")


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
    """Ouvre un GRIB2 (grille non structurée ICON-EU) et retourne les valeurs 1D."""
    if not fichier or not os.path.exists(fichier):
        return None
    try:
        with xr.open_dataset(fichier, engine="cfgrib") as ds:
            nom_var = list(ds.data_vars)[0]
            return np.asarray(ds[nom_var].values).ravel()
    except Exception as e:
        print(f"   [!] Erreur lecture GRIB2 {fichier} : {e}")
        return None


def charger_coordonnees_zone(session: requests.Session, run_dt: datetime) -> tuple:
    """Télécharge CLAT et CLON (grille fixe ICON-EU) et construit le masque de la zone."""
    print("\n>> Téléchargement des coordonnées grille (CLAT/CLON)...")
    chemin_lat = os.path.join(DOSSIER_TMP, "clat.grib2")
    chemin_lon = os.path.join(DOSSIER_TMP, "clon.grib2")

    # La grille ICON-EU est fixe : si absent du run courant, tenter le cycle précédent
    for decalage in (0, 3, 6):
        dt_coord = run_dt - timedelta(hours=decalage)
        ok_lat = telecharger_fichier(session, generer_url(dt_coord, "CLAT", 0), chemin_lat)
        ok_lon = telecharger_fichier(session, generer_url(dt_coord, "CLON", 0), chemin_lon)
        if ok_lat and ok_lon:
            lats = charger_tableau_grib(chemin_lat)
            lons = charger_tableau_grib(chemin_lon)
            if lats is not None and lons is not None and len(lats) == len(lons):
                masque = (
                    (lats >= LAT_MIN)
                    & (lats <= LAT_MAX)
                    & (lons >= LON_MIN)
                    & (lons <= LON_MAX)
                )
                print(f"   -> {int(masque.sum())} points dans la zone cible (sur {len(lats)}).")
                return masque, lats[masque], lons[masque]

    raise Exception("Impossible de récupérer les coordonnées CLAT/CLON ICON-EU.")


def extraire_points_orages(
    fichiers: dict,
    masque_zone: np.ndarray,
    lats_zone: np.ndarray,
    lons_zone: np.ndarray,
) -> list:
    """Croise CAPE, CIN et HTOP_CON sur la zone cible et retourne les points CB détectés."""
    cape_brut = charger_tableau_grib(fichiers.get("CAPE_ML"))
    if cape_brut is None or len(cape_brut) != len(masque_zone):
        return []

    cin_brut = charger_tableau_grib(fichiers.get("CIN_ML"))
    if cin_brut is None or len(cin_brut) != len(masque_zone):
        return []

    cape = cape_brut[masque_zone]
    cin = cin_brut[masque_zone]

    htop_disponible = fichiers.get("HTOP_CON") is not None
    htop = None
    if htop_disponible:
        htop_brut = charger_tableau_grib(fichiers["HTOP_CON"])
        if htop_brut is None or len(htop_brut) != len(masque_zone):
            htop_disponible = False
            print("   [!] HTOP_CON illisible, poursuite avec CAPE/CIN seuls.")
        else:
            htop = htop_brut[masque_zone]

    # Sentinelle CIN DWD : -999.9 = aucune parcelle convective trouvée => point exclu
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
        return []

    lats_sel = np.round(lats_zone[condition_cb], 4)
    lons_sel = np.round(lons_zone[condition_cb], 4)
    capes_sel = cape[condition_cb].astype(int)
    cins_sel = cin[condition_cb].astype(int)

    if htop_disponible:
        tops_sel = [top_cb_depuis_htop(float(v)) for v in htop[condition_cb]]
    else:
        tops_sel = [calculer_top_cb_empirique(float(v)) for v in cape[condition_cb]]

    return [
        {
            "lat": float(la),
            "lon": float(lo),
            "cape": int(ca),
            "cin": int(ci),
            "top_cb": int(tp),
            "modele": "ICON-EU",
        }
        for la, lo, ca, ci, tp in zip(lats_sel, lons_sel, capes_sel, cins_sel, tops_sel)
    ]


def ecrire_json_atomique(sortie: dict, chemin: str):
    """Écrit dans un fichier temporaire puis remplace atomiquement le fichier cible.
    Évite que le frontend lise un JSON tronqué pendant l'écriture."""
    chemin_tmp = chemin + ".tmp"
    with open(chemin_tmp, "w", encoding="utf-8") as f:
        json.dump(sortie, f, ensure_ascii=False, indent=2)
    os.replace(chemin_tmp, chemin)


def main():
    os.makedirs(DOSSIER_TMP, exist_ok=True)
    os.makedirs(os.path.dirname(FICHIER_SORTIE) or ".", exist_ok=True)
    nettoyer_fichiers_tmp()

    session = creer_session()
    run_dt = trouver_dernier_run(session)
    masque_zone, lats_zone, lons_zone = charger_coordonnees_zone(session, run_dt)

    orages_par_heure = {}
    pas_horaires_dispos = []
    echeances_manquantes = []

    print(f"\n>> Traitement des {len(ECHEANCES_CIBLES)} échéances ciblées...")

    for ech in ECHEANCES_CIBLES:
        print(f"\n--- Échéance H+{ech} ---")

        fichiers = {}
        erreur_fatale = False
        for param in PARAMETRES:
            chemin = os.path.join(DOSSIER_TMP, f"{param.lower()}_{ech:03d}.grib2")
            url = generer_url(run_dt, param, ech)
            succes = telecharger_fichier(session, url, chemin)

            if not succes:
                if param == "HTOP_CON":
                    # HTOP_CON manquant : on continue en mode dégradé (CAPE/CIN seuls)
                    fichiers[param] = None
                else:
                    # CAPE ou CIN manquant : échéance inexploitable
                    print(f"   [!] {param} indisponible pour H+{ech}, passage au suivant.")
                    erreur_fatale = True
                    break
            else:
                fichiers[param] = chemin

        if erreur_fatale:
            echeances_manquantes.append(ech)
            continue

        points_orages = extraire_points_orages(fichiers, masque_zone, lats_zone, lons_zone)
        print(f"   -> {len(points_orages)} points CB détectés.")

        if len(points_orages) > 0:
            orages_par_heure[ech] = points_orages
            pas_horaires_dispos.append(ech)

    nettoyer_fichiers_tmp()

    if echeances_manquantes:
        print(f"\n>> Échéances manquantes : {echeances_manquantes}")

    print("\n>> Structuration au format historique avec clustering des cellules...")

    cellules_par_heure = traiter_previsions_orages(orages_par_heure)

    previsions_liste = []
    for h in pas_horaires_dispos:
        validite = run_dt + timedelta(hours=h)
        previsions_liste.append({
            "heure": h,
            "validite_utc": validite.strftime("%Y-%m-%dT%H:%M:%SZ"),
            "points": orages_par_heure.get(h, []),
            "cellules": cellules_par_heure.get(h, []),
        })

    sortie = {
        "genere_le": datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ"),
        "heure_reference": run_dt.strftime("%Y-%m-%dT%H:%M:%SZ"),
        "run_modele": f"{run_dt.hour:02d}Z",
        "timezone": "UTC",
        "pas_horaires": pas_horaires_dispos,
        "echeances_manquantes": echeances_manquantes,
        "previsions": previsions_liste,
        "source": "ICON-EU (via DWD Opendata v1)",
    }

    ecrire_json_atomique(sortie, FICHIER_SORTIE)

    print(f"\n>> Fichier généré avec succès : {FICHIER_SORTIE}")


if __name__ == "__main__":
    main()
