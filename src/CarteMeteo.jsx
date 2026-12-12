import { useEffect, useMemo, useRef } from "react";
import maplibregl from "maplibre-gl";
import "maplibre-gl/dist/maplibre-gl.css";
import { lisserPolygoneGeoJSON } from "./utils/meteo";

function iconeTendanceLabel(tendance) {
  if (tendance === "en_developpement") return " ↗";
  if (tendance === "stable") return " →";
  if (tendance === "en_dissipation") return " ↘";
  return "";
}

const EMPTY_ATC_FC = { type: "FeatureCollection", features: [] };

function construirePointsFC(points) {
  const features = [];
  for (const p of points) {
    const lon = Number(p.lon);
    const lat = Number(p.lat);
    const cape = Number(p.cape);
    if (!Number.isFinite(lon) || !Number.isFinite(lat) || !Number.isFinite(cape) || cape < 500) {
      continue;
    }
    features.push({
      type: "Feature",
      geometry: { type: "Point", coordinates: [lon, lat] },
      properties: {
        cape,
        cin: Number(p.cin ?? 0),
        top_cb: Number(p.top_cb ?? 0),
        modele: p.modele || "ICON-EU",
      },
    });
  }
  return { type: "FeatureCollection", features };
}

function construireCellulesFC(cellules) {
  const features = [];
  const labelFeatures = [];
  for (const cell of cellules) {
    if (!cell?.polygone_geojson) continue;
    const props = {
      id: cell.id,
      classe_couverture: cell.classe_couverture,
      tendance: cell.tendance,
      classe_sommet: cell.classe_sommet,
      couverture_pct: cell.couverture_pct,
      cape_max: cell.cape_max,
      cin_min: cell.cin_min,
      top_cb_fl_max: cell.top_cb_fl_max,
      label_fl: `FL${cell.top_cb_fl_max}${iconeTendanceLabel(cell.tendance)}`,
      nb_points: cell.nb_points,
      aire_km2: cell.aire_km2,
      lat_centre: cell.lat_centre,
      lon_centre: cell.lon_centre,
      secteurs_atc_str: Array.isArray(cell.secteurs_atc) ? cell.secteurs_atc.join(" · ") : "",
      vitesse_kmh: Number.isFinite(cell.vitesse_kmh) ? cell.vitesse_kmh : -1,
      cap_deg: Number.isFinite(cell.cap_deg) ? cell.cap_deg : -1,
      confiance: cell.confiance || "",
      score_modeles: Number.isFinite(cell.score_modeles) ? cell.score_modeles : -1,
      nb_modeles_eval: Number.isFinite(cell.nb_modeles_eval) ? cell.nb_modeles_eval : 0,
      arome_confirme: cell.arome_confirme === true ? 1 : cell.arome_confirme === false ? 0 : -1,
    };
    features.push({
      type: "Feature",
      geometry: lisserPolygoneGeoJSON(cell.polygone_geojson, 2),
      properties: props,
    });
    if (Number.isFinite(cell.lon_centre) && Number.isFinite(cell.lat_centre)) {
      labelFeatures.push({
        type: "Feature",
        geometry: { type: "Point", coordinates: [cell.lon_centre, cell.lat_centre] },
        properties: props,
      });
    }
  }
  return {
    polys: { type: "FeatureCollection", features },
    labels: { type: "FeatureCollection", features: labelFeatures },
  };
}

export default function CarteMeteo({
  points = [],
  cellules = [],
  secteursAtc = null,
  showHeatmap = true,
  showCellules = true,
  showLabels = true,
  showAtc = true,
  showRadar = false,
  radarTileUrl = null,
  selectedCellId = null,
  focusTarget = null,
  onSurvol,
  onCellSelect,
}) {
  const containerRef = useRef(null);
  const mapRef = useRef(null);
  const loadedRef = useRef(false);

  const onSurvolRef = useRef(onSurvol);
  const onCellSelectRef = useRef(onCellSelect);

  const pointsMemo = useMemo(() => construirePointsFC(points), [points]);
  const cellulesMemo = useMemo(() => construireCellulesFC(cellules), [cellules]);
  const atcMemo = useMemo(() => secteursAtc || EMPTY_ATC_FC, [secteursAtc]);

  const latestRef = useRef({
    pointsFC: pointsMemo,
    cellulesFC: cellulesMemo,
    atcFC: atcMemo,
    cellulesRaw: cellules,
    showHeatmap,
    showCellules,
    showLabels,
    showAtc,
    showRadar,
    radarTileUrl,
    selectedCellId,
  });

  useEffect(() => {
    onSurvolRef.current = onSurvol;
    onCellSelectRef.current = onCellSelect;
    latestRef.current = {
      pointsFC: pointsMemo,
      cellulesFC: cellulesMemo,
      atcFC: atcMemo,
      cellulesRaw: cellules,
      showHeatmap,
      showCellules,
      showLabels,
      showAtc,
      showRadar,
      radarTileUrl,
      selectedCellId,
    };
  }, [
    onSurvol,
    onCellSelect,
    pointsMemo,
    cellulesMemo,
    atcMemo,
    cellules,
    showHeatmap,
    showCellules,
    showLabels,
    showAtc,
    showRadar,
    radarTileUrl,
    selectedCellId,
  ]);

  useEffect(() => {
    const map = new maplibregl.Map({
      container: containerRef.current,
      style: "https://basemaps.cartocdn.com/gl/dark-matter-gl-style/style.json",
      center: [5.5, 47.0],
      zoom: 4.8,
      minZoom: 3.8,
      maxZoom: 11,
      maxBounds: [
        [-12, 34],
        [22, 59],
      ],
      scrollZoom: true,
      attributionControl: false,
    });

    map.addControl(
      new maplibregl.NavigationControl({ showCompass: false }),
      "bottom-right"
    );
    map.addControl(
      new maplibregl.ScaleControl({ maxWidth: 110, unit: "metric" }),
      "bottom-left"
    );
    map.addControl(
      new maplibregl.AttributionControl({ compact: true }),
      "bottom-left"
    );

    map.on("load", () => {
      loadedRef.current = true;
      const cur = latestRef.current;

      map.addSource("cape-points", { type: "geojson", data: cur.pointsFC });
      map.addSource("secteurs-atc", { type: "geojson", data: cur.atcFC });
      map.addSource("cellules-polys", { type: "geojson", data: cur.cellulesFC.polys });
      map.addSource("cellules-labels-src", { type: "geojson", data: cur.cellulesFC.labels });

      // 1. Nappe CAPE continue (style Windy)
      map.addLayer({
        id: "cape-heatmap",
        type: "heatmap",
        source: "cape-points",
        layout: {
          visibility: cur.showHeatmap ? "visible" : "none",
        },
        paint: {
          "heatmap-weight": [
            "interpolate",
            ["linear"],
            ["get", "cape"],
            400, 0.1,
            1000, 0.45,
            2000, 0.78,
            3200, 1.0,
          ],
          "heatmap-intensity": [
            "interpolate",
            ["linear"],
            ["zoom"],
            4, 0.85,
            8, 1.5,
          ],
          "heatmap-radius": [
            "interpolate",
            ["linear"],
            ["zoom"],
            4, 14,
            6, 26,
            9, 48,
          ],
          "heatmap-color": [
            "interpolate",
            ["linear"],
            ["heatmap-density"],
            0, "rgba(0, 0, 0, 0)",
            0.15, "rgba(56, 189, 248, 0.35)",
            0.35, "rgba(250, 204, 21, 0.58)",
            0.60, "rgba(249, 115, 22, 0.72)",
            0.82, "rgba(236, 72, 153, 0.82)",
            1.0, "rgba(168, 85, 247, 0.90)",
          ],
          "heatmap-opacity": 0.78,
          "heatmap-opacity-transition": { duration: 300 },
        },
      });

      // 1b. Contour et label LFEE ACC uniquement
      map.addLayer({
        id: "atc-acc-line",
        type: "line",
        source: "secteurs-atc",
        layout: {
          visibility: cur.showAtc ? "visible" : "none",
        },
        paint: {
          "line-color": "rgba(56, 189, 248, 0.65)",
          "line-width": 1.8,
        },
      });

      map.addLayer({
        id: "atc-acc-labels",
        type: "symbol",
        source: "secteurs-atc",
        layout: {
          visibility: cur.showAtc ? "visible" : "none",
          "text-field": "LFEE ACC",
          "text-size": 11,
          "text-letter-spacing": 0.12,
          "text-allow-overlap": false,
        },
        paint: {
          "text-color": "rgba(125, 211, 252, 0.85)",
          "text-halo-color": "rgba(7, 11, 20, 0.9)",
          "text-halo-width": 1.4,
        },
      });

      // 2. Remplissage cellules CB lissées
      map.addLayer({
        id: "cellules-fill",
        type: "fill",
        source: "cellules-polys",
        layout: {
          visibility: cur.showCellules ? "visible" : "none",
        },
        paint: {
          "fill-color": [
            "match",
            ["get", "classe_couverture"],
            "forte", "#e879f9",
            "moyenne", "#fb923c",
            "eparse", "#facc15",
            "#94a3b8",
          ],
          "fill-opacity": [
            "match",
            ["get", "classe_couverture"],
            "forte", 0.22,
            "moyenne", 0.16,
            "eparse", 0.10,
            0.08,
          ],
        },
      });

      // 3. Halo doux autour des cellules (sans lignes sèches ni pointillés)
      map.addLayer({
        id: "cellules-glow",
        type: "line",
        source: "cellules-polys",
        layout: {
          visibility: cur.showCellules ? "visible" : "none",
          "line-cap": "round",
          "line-join": "round",
        },
        paint: {
          "line-color": [
            "match",
            ["get", "classe_couverture"],
            "forte", "#e879f9",
            "moyenne", "#fb923c",
            "eparse", "#facc15",
            "#94a3b8",
          ],
          "line-width": 6,
          "line-blur": 7,
          "line-opacity": 0.32,
        },
      });

      // 4. Contour discret au survol uniquement
      map.addLayer({
        id: "cellules-hover",
        type: "line",
        source: "cellules-polys",
        filter: ["==", ["get", "id"], ""],
        layout: {
          visibility: cur.showCellules ? "visible" : "none",
          "line-cap": "round",
          "line-join": "round",
        },
        paint: {
          "line-color": "#7dd3fc",
          "line-width": 1.6,
          "line-opacity": 0.85,
        },
      });

      // 5. Contour sélection active
      map.addLayer({
        id: "cellules-selected",
        type: "line",
        source: "cellules-polys",
        filter: ["==", ["get", "id"], cur.selectedCellId || ""],
        layout: {
          visibility: cur.showCellules ? "visible" : "none",
          "line-cap": "round",
          "line-join": "round",
        },
        paint: {
          "line-color": "#ffffff",
          "line-width": 2.4,
          "line-opacity": 0.95,
        },
      });

      // 6. Badges sommet FL + tendance
      map.addLayer({
        id: "cellules-labels",
        type: "symbol",
        source: "cellules-labels-src",
        layout: {
          visibility: cur.showCellules && cur.showLabels ? "visible" : "none",
          "text-field": ["get", "label_fl"],
          "text-size": 11,
          "text-allow-overlap": false,
          "text-padding": 4,
        },
        paint: {
          "text-color": [
            "match",
            ["get", "tendance"],
            "en_developpement", "#6ee7b7",
            "#f8fafc",
          ],
          "text-halo-color": "rgba(7, 11, 20, 0.9)",
          "text-halo-width": 1.6,
        },
      });
    });

    map.on("mousemove", (e) => {
      if (!loadedRef.current || !onSurvolRef.current) return;

      const cur = latestRef.current;
      if (cur.showCellules && map.getLayer("cellules-fill")) {
        const hits = map.queryRenderedFeatures(e.point, {
          layers: ["cellules-fill"],
        });
        if (hits.length > 0) {
          map.getCanvas().style.cursor = "pointer";
          const p = hits[0].properties;
          if (map.getLayer("cellules-hover")) {
            map.setFilter("cellules-hover", ["==", ["get", "id"], p.id]);
          }
          onSurvolRef.current({
            type: "cellule",
            id: p.id,
            classe_sommet: p.classe_sommet,
            classe_couverture: p.classe_couverture,
            couverture_pct: Number(p.couverture_pct),
            tendance: p.tendance,
            cape_max: Number(p.cape_max),
            top_cb_fl_max: Number(p.top_cb_fl_max),
            nb_points: Number(p.nb_points),
            secteurs_atc_str: p.secteurs_atc_str || "",
            vitesse_kmh: Number(p.vitesse_kmh),
            cap_deg: Number(p.cap_deg),
            confiance: p.confiance || "",
            score_modeles: Number(p.score_modeles),
            nb_modeles_eval: Number(p.nb_modeles_eval),
            arome_confirme: Number(p.arome_confirme),
            x: e.point.x,
            y: e.point.y,
          });
          return;
        }
      }

      map.getCanvas().style.cursor = "";
      if (map.getLayer("cellules-hover")) {
        map.setFilter("cellules-hover", ["==", ["get", "id"], ""]);
      }

      // Sinon recherche du point convectif le plus proche à l'écran (<= 18 px)
      let meilleur = null;
      let distMinSq = 18 * 18;
      for (const feat of cur.pointsFC.features) {
        const [lon, lat] = feat.geometry.coordinates;
        const proj = map.project([lon, lat]);
        const dx = proj.x - e.point.x;
        const dy = proj.y - e.point.y;
        const dSq = dx * dx + dy * dy;
        if (dSq <= distMinSq) {
          distMinSq = dSq;
          meilleur = feat.properties;
        }
      }

      if (meilleur) {
        onSurvolRef.current({
          type: "point",
          cape: Number(meilleur.cape),
          top_cb: Number(meilleur.top_cb),
          modele: meilleur.modele,
          x: e.point.x,
          y: e.point.y,
        });
      } else {
        onSurvolRef.current(null);
      }
    });

    map.on("click", "cellules-fill", (e) => {
      if (!e.features?.length || !onCellSelectRef.current) return;
      const cellId = e.features[0].properties?.id;
      const found = latestRef.current.cellulesRaw.find((c) => c.id === cellId);
      if (found) onCellSelectRef.current(found);
    });

    map.getCanvas().addEventListener("mouseleave", () => {
      if (map.getLayer("cellules-hover")) {
        map.setFilter("cellules-hover", ["==", ["get", "id"], ""]);
      }
      if (onSurvolRef.current) onSurvolRef.current(null);
    });

    mapRef.current = map;

    return () => {
      loadedRef.current = false;
      mapRef.current = null;
      map.remove();
    };
  }, []);

  // Mise à jour des données sans recréer les couches
  useEffect(() => {
    const map = mapRef.current;
    if (!map || !loadedRef.current) return;
    map.getSource("cape-points")?.setData(pointsMemo);
    map.getSource("cellules-polys")?.setData(cellulesMemo.polys);
    map.getSource("cellules-labels-src")?.setData(cellulesMemo.labels);
  }, [pointsMemo, cellulesMemo]);

  useEffect(() => {
    const map = mapRef.current;
    if (!map || !loadedRef.current) return;
    map.getSource("secteurs-atc")?.setData(atcMemo);
  }, [atcMemo]);

  // Visibilité des couches et sélection
  useEffect(() => {
    const map = mapRef.current;
    if (!map || !loadedRef.current) return;

    if (map.getLayer("cape-heatmap")) {
      map.setLayoutProperty("cape-heatmap", "visibility", showHeatmap ? "visible" : "none");
    }

    const visAtc = showAtc ? "visible" : "none";
    for (const id of ["atc-acc-line", "atc-acc-labels"]) {
      if (map.getLayer(id)) {
        map.setLayoutProperty(id, "visibility", visAtc);
      }
    }

    const visCell = showCellules ? "visible" : "none";
    for (const id of [
      "cellules-fill",
      "cellules-glow",
      "cellules-hover",
      "cellules-selected",
    ]) {
      if (map.getLayer(id)) {
        map.setLayoutProperty(id, "visibility", visCell);
      }
    }

    if (map.getLayer("cellules-selected")) {
      map.setFilter("cellules-selected", ["==", ["get", "id"], selectedCellId || ""]);
    }

    if (map.getLayer("cellules-labels")) {
      map.setLayoutProperty(
        "cellules-labels",
        "visibility",
        showCellules && showLabels ? "visible" : "none"
      );
    }
  }, [showHeatmap, showCellules, showLabels, showAtc, selectedCellId]);

  // Couche radar RainViewer optionnelle
  useEffect(() => {
    const map = mapRef.current;
    if (!map || !loadedRef.current) return;

    const hasLayer = Boolean(map.getLayer("rainviewer-radar"));
    const hasSource = Boolean(map.getSource("rainviewer-src"));

    if (!showRadar || !radarTileUrl) {
      if (hasLayer) map.setLayoutProperty("rainviewer-radar", "visibility", "none");
      return;
    }

    if (hasSource) {
      map.removeLayer("rainviewer-radar");
      map.removeSource("rainviewer-src");
    }

    map.addSource("rainviewer-src", {
      type: "raster",
      tiles: [radarTileUrl],
      tileSize: 256,
      attribution: "Radar météo par RainViewer",
    });

    const beforeId = map.getLayer("cellules-fill") ? "cellules-fill" : undefined;
    map.addLayer(
      {
        id: "rainviewer-radar",
        type: "raster",
        source: "rainviewer-src",
        paint: {
          "raster-opacity": 0.58,
          "raster-fade-duration": 200,
        },
      },
      beforeId
    );
  }, [showRadar, radarTileUrl]);

  // Centrage fluide (clic cellule ou recherche Photon)
  useEffect(() => {
    const map = mapRef.current;
    if (!map || !focusTarget) return;
    if (!Number.isFinite(focusTarget.lon) || !Number.isFinite(focusTarget.lat)) return;
    map.flyTo({
      center: [focusTarget.lon, focusTarget.lat],
      zoom: focusTarget.zoom || 7.5,
      duration: 900,
      essential: true,
    });
  }, [focusTarget]);

  return (
    <div
      ref={containerRef}
      className="carte-container"
      style={{ width: "100%", height: "100vh" }}
    />
  );
}
