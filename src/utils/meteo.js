export function couleurCAPE(cape) {
  if (cape < 500) return [0, 0, 0, 0];
  if (cape < 1500) return [250, 204, 21, 180];
  if (cape < 2500) return [249, 115, 22, 200];
  return [232, 121, 249, 220];
}

export function texteRisque(cape) {
  if (cape < 500) return "Négligeable";
  if (cape < 1500) return "Risque modéré";
  if (cape < 2500) return "Risque fort";
  return "Risque extrême";
}

export function formaterTU(date) {
  return (
    date.toLocaleTimeString("fr-FR", {
      hour: "2-digit",
      minute: "2-digit",
      timeZone: "UTC",
    }) + " TU"
  );
}

export function formaterDateTU(date) {
  return date.toLocaleDateString("fr-FR", {
    day: "2-digit",
    month: "2-digit",
    timeZone: "UTC",
  });
}

export function formaterJourTU(date) {
  return date.toLocaleDateString("fr-FR", {
    weekday: "short",
    timeZone: "UTC",
  });
}

function lisserAnneauChaikin(anneau, iterations = 2) {
  if (!Array.isArray(anneau) || anneau.length < 4) return anneau;

  let pts = anneau.slice(0, -1);
  if (pts.length < 3) return anneau;

  for (let it = 0; it < iterations; it++) {
    const suivant = [];
    for (let i = 0; i < pts.length; i++) {
      const p0 = pts[i];
      const p1 = pts[(i + 1) % pts.length];
      suivant.push([
        0.75 * p0[0] + 0.25 * p1[0],
        0.75 * p0[1] + 0.25 * p1[1],
      ]);
      suivant.push([
        0.25 * p0[0] + 0.75 * p1[0],
        0.25 * p0[1] + 0.75 * p1[1],
      ]);
    }
    pts = suivant;
  }

  return [...pts, pts[0]];
}

export function lisserPolygoneGeoJSON(geometry, iterations = 2) {
  if (!geometry || !geometry.coordinates) return geometry;
  if (geometry.type === "Polygon") {
    return {
      ...geometry,
      coordinates: geometry.coordinates.map((anneau) =>
        lisserAnneauChaikin(anneau, iterations)
      ),
    };
  }
  if (geometry.type === "MultiPolygon") {
    return {
      ...geometry,
      coordinates: geometry.coordinates.map((poly) =>
        poly.map((anneau) => lisserAnneauChaikin(anneau, iterations))
      ),
    };
  }
  return geometry;
}

function pointDansAnneau(lon, lat, anneau) {
  let dedans = false;
  for (let i = 0, j = anneau.length - 1; i < anneau.length; j = i++) {
    const xi = anneau[i][0];
    const yi = anneau[i][1];
    const xj = anneau[j][0];
    const yj = anneau[j][1];
    const intersect =
      yi > lat !== yj > lat &&
      lon < ((xj - xi) * (lat - yi)) / (yj - yi + 1e-12) + xi;
    if (intersect) dedans = !dedans;
  }
  return dedans;
}

function pointDansPolygoneGeoJSON(lon, lat, geometry) {
  if (!geometry || !geometry.coordinates) return false;
  if (geometry.type === "Polygon") {
    return pointDansAnneau(lon, lat, geometry.coordinates[0] || []);
  }
  if (geometry.type === "MultiPolygon") {
    return geometry.coordinates.some((poly) =>
      pointDansAnneau(lon, lat, poly[0] || [])
    );
  }
  return false;
}

export function detecterAccsCellule(cell, accFeatures = []) {
  if (!cell || !accFeatures.length) return [];
  const pointsTest = [[cell.lon_centre, cell.lat_centre]];
  const coords =
    cell.polygone_geojson?.type === "Polygon"
      ? cell.polygone_geojson.coordinates[0] || []
      : [];
  const step = Math.max(1, Math.floor(coords.length / 8));
  for (let i = 0; i < coords.length; i += step) {
    pointsTest.push(coords[i]);
  }

  const trouves = [];
  for (const feat of accFeatures) {
    const id = feat.properties?.id;
    if (!id) continue;
    const hit = pointsTest.some(([lon, lat]) =>
      pointDansPolygoneGeoJSON(lon, lat, feat.geometry)
    );
    if (hit) trouves.push(id);
  }
  return trouves;
}

export async function rechercherLieuPhoton(query, signal) {
  const q = query.trim();
  if (q.length < 2) return [];
  const params = new URLSearchParams({
    q,
    limit: "5",
    lang: "fr",
    bbox: "-6.5,37.0,18.5,55.5",
  });
  const res = await fetch(`https://photon.komoot.io/api/?${params.toString()}`, {
    signal,
  });
  if (!res.ok) throw new Error("Erreur Photon");
  const json = await res.json();
  return (json.features || []).map((f, idx) => {
    const props = f.properties || {};
    const [lon, lat] = f.geometry?.coordinates || [0, 0];
    const details = [props.postcode, props.city || props.county, props.state]
      .filter(Boolean)
      .filter((v, i, a) => a.indexOf(v) === i);
    return {
      id: `${props.osm_id || idx}_${lon}_${lat}`,
      nom: props.name || details[0] || "Lieu",
      contexte: details.join(" · "),
      lon: Number(lon),
      lat: Number(lat),
    };
  });
}

const MODELES_OPEN_METEO = [
  { key: "meteofrance_arome_france", label: "AROME" },
  { key: "icon_d2", label: "ICON-D2" },
  { key: "icon_eu", label: "ICON-EU" },
  { key: "meteofrance_arpege_europe", label: "ARPEGE" },
  { key: "ecmwf_ifs025", label: "ECMWF" },
];

export async function chargerConsensusOpenMeteo(lat, lon, validiteUtc, signal) {
  const dateTarget = validiteUtc ? new Date(validiteUtc) : null;
  const estHistorique =
    dateTarget &&
    Number.isFinite(dateTarget.getTime()) &&
    Date.now() - dateTarget.getTime() > 24 * 3600 * 1000;

  const baseUrl = estHistorique
    ? "https://historical-forecast-api.open-meteo.com/v1/forecast"
    : "https://api.open-meteo.com/v1/forecast";

  const params = new URLSearchParams({
    latitude: Number(lat).toFixed(4),
    longitude: Number(lon).toFixed(4),
    hourly: "cape,precipitation,wind_gusts_10m",
    models: MODELES_OPEN_METEO.map((m) => m.key).join(","),
    timezone: "UTC",
  });

  if (estHistorique) {
    const jour = validiteUtc.slice(0, 10);
    params.set("start_date", jour);
    params.set("end_date", jour);
  } else {
    params.set("forecast_days", "2");
  }

  const res = await fetch(`${baseUrl}?${params.toString()}`, { signal });
  if (!res.ok) throw new Error("Open-Meteo indisponible");
  const data = await res.json();
  const hourly = data.hourly || {};
  const times = Array.isArray(hourly.time) ? hourly.time : [];

  const targetHour = validiteUtc ? `${validiteUtc.slice(0, 13)}:00` : null;
  const idxExact = targetHour ? times.indexOf(targetHour) : -1;

  const valAt = (arr, isFloat = false) => {
    if (!Array.isArray(arr)) return null;
    if (idxExact >= 0) {
      const v = arr[idxExact];
      if (typeof v !== "number" || !Number.isFinite(v)) return null;
      return isFloat ? Number(v.toFixed(1)) : Math.round(v);
    }
    const nums = arr.slice(0, 24).filter((v) => typeof v === "number" && Number.isFinite(v));
    if (!nums.length) return null;
    const m = Math.max(...nums);
    return isFloat ? Number(m.toFixed(1)) : Math.round(m);
  };

  return {
    exactTime: idxExact >= 0 ? targetHour : null,
    isHistorical: Boolean(estHistorique && idxExact >= 0),
    isFallback24h: idxExact < 0,
    rows: MODELES_OPEN_METEO.map((m) => ({
      modele: m.label,
      cape: valAt(hourly[`cape_${m.key}`], false),
      pluieMm: valAt(hourly[`precipitation_${m.key}`], true),
      rafaleKmh: valAt(hourly[`wind_gusts_10m_${m.key}`], false),
    })),
  };
}

export async function chargerDernierRadarRainViewer(signal) {
  const res = await fetch(
    "https://api.rainviewer.com/public/weather-maps.json",
    { signal }
  );
  if (!res.ok) throw new Error("RainViewer indisponible");
  const json = await res.json();
  const host = json.host;
  const past = json.radar?.past || [];
  const derniere = past[past.length - 1];
  if (!host || !derniere?.path) {
    throw new Error("Aucune image radar disponible");
  }
  return {
    tileUrl: `${host}${derniere.path}/256/{z}/{x}/{y}/2/1_1.png`,
    timestamp: derniere.time,
  };
}
