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

export async function chargerConsensusOpenMeteo(lat, lon, signal) {
  const params = new URLSearchParams({
    latitude: Number(lat).toFixed(4),
    longitude: Number(lon).toFixed(4),
    hourly: "cape,precipitation,wind_gusts_10m",
    models: MODELES_OPEN_METEO.map((m) => m.key).join(","),
    forecast_days: "1",
    timezone: "UTC",
  });
  const res = await fetch(
    `https://api.open-meteo.com/v1/forecast?${params.toString()}`,
    { signal }
  );
  if (!res.ok) throw new Error("Open-Meteo indisponible");
  const data = await res.json();
  const hourly = data.hourly || {};

  const maxOf = (arr) => {
    if (!Array.isArray(arr)) return null;
    const nums = arr.filter((v) => typeof v === "number" && Number.isFinite(v));
    return nums.length ? Math.round(Math.max(...nums)) : null;
  };

  const sumMaxRain = (arr) => {
    if (!Array.isArray(arr)) return null;
    const nums = arr.filter((v) => typeof v === "number" && Number.isFinite(v));
    return nums.length ? Number(Math.max(...nums).toFixed(1)) : null;
  };

  return MODELES_OPEN_METEO.map((m) => ({
    modele: m.label,
    capeMax: maxOf(hourly[`cape_${m.key}`]),
    pluieMaxMm: sumMaxRain(hourly[`precipitation_${m.key}`]),
    rafaleMaxKmh: maxOf(hourly[`wind_gusts_10m_${m.key}`]),
  }));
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
