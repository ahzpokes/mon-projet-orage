# Orage Control — Prévision Convective (ATFCM / LFEE ACC)

Outil web de visualisation des cellules convectives (CB) et d'aide à la décision ATFCM sur la France et les pays limitrophes (Angleterre, Belgique, Allemagne, Suisse, Italie), avec contour du secteur **LFEE ACC**.

## Architecture

### 1. Pipeline météo Python (`generer_meteo.py` + `clustering_orages.py`)
- Interroge l'API **DWD Opendata NWP v1** en mode hybride :
  - **ICON-D2 (~2,2 km)** sur le cœur Europe (`CAPE_ML`, `CIN_ML`, `DBZ_CMAX >= 35 dBZ`)
  - **ICON-EU (~7 km)** en périphérie et en repli (`CAPE_ML`, `CIN_ML`, `HTOP_CON >= 2500 m`)
- Regroupe les points convectifs en cellules via DBSCAN (`clustering_orages.py`) : enveloppe concave/convexe lissée (Chaikin), capsule pour amas de 2 points/colinéaires, taux de couverture, sommet (`FL`), suivi temporel par IoU + advection (`vitesse_kmh`, `cap_deg`), et traçabilité du déclencheur (`htop_disponible`).
- Génère `public/previsions_orages.json` (écriture atomique). Une copie estivale de démonstration est conservée dans `public/demo_24aout.json`.

### 2. Interface web (`src/`)
- **React 19 + Vite + MapLibre GL** :
  - Nappe CAPE continue, cellules CB lissées avec halo doux, badges `FL` + tendance, et contour `LFEE ACC` (`public/secteurs_atc.geojson`).
  - Bascule **Temps réel / Démo 24 août** (repli automatique sur la démo si le run temps réel est calme sans cellule).
  - Recherche de lieux (**Photon / OSM**), radar pluie observé (**RainViewer**), et fiche consensus multi-modèles alignée sur l'heure sélectionnée (**Open-Meteo** : AROME, ICON-D2, ICON-EU, ARPEGE, ECMWF).

## Commandes utiles

### Frontend
```bash
npm install
npm run dev      # serveur local http://localhost:5173/mon-projet-orage/
npm run lint     # ESLint
npm run build    # build production dans dist/
```

### Pipeline Python (`.venv`)
```bash
python -m venv .venv
.\.venv\Scripts\pip install -r requirements.txt
.\.venv\Scripts\python generer_meteo.py
```

## Déploiement
Le workflow GitHub Actions (`.github/workflows/meteo.yml`) exécute `generer_meteo.py` toutes les 3 h, commit `public/previsions_orages.json` s'il a changé, exécute `npm run lint` + `npm run build` et déploie sur GitHub Pages.
