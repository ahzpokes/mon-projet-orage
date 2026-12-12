import { useCallback, useEffect, useMemo, useState } from "react";
import CarteMeteo from "./CarteMeteo";
import PanneauCellules from "./PanneauCellules";
import {
  chargerConsensusOpenMeteo,
  chargerDernierRadarRainViewer,
  couleurCAPE,
  detecterAccsCellule,
  formaterDateTU,
  formaterJourTU,
  formaterTU,
  rechercherLieuPhoton,
  texteRisque,
} from "./utils/meteo";
import "./styles.css";

const VITESSES = [
  { label: "0.5×", ms: 1200 },
  { label: "1×", ms: 700 },
  { label: "2×", ms: 350 },
];

function preparerDonnees(data) {
  const previsions = Array.isArray(data.previsions)
    ? [...data.previsions].sort((a, b) => Number(a.heure) - Number(b.heure))
    : [];
  const heureRef = new Date(data.heure_reference || data.genere_le);
  const ageHeures = (Date.now() - heureRef.getTime()) / 3600000;
  const totalCellules = previsions.reduce(
    (acc, p) => acc + (Array.isArray(p.cellules) ? p.cellules.length : 0),
    0
  );

  let indexInit = 0;
  if (ageHeures <= 12 && previsions.length > 0) {
    const now = Date.now();
    let bestDiff = Infinity;
    previsions.forEach((p, idx) => {
      const t = p.validite_utc
        ? new Date(p.validite_utc).getTime()
        : heureRef.getTime() + Number(p.heure) * 3600000;
      const diff = Math.abs(t - now);
      if (diff < bestDiff) {
        bestDiff = diff;
        indexInit = idx;
      }
    });
  }

  return {
    donnees: { ...data, previsions, ageHeures },
    totalCellules,
    indexInit,
  };
}

export default function App() {
  const [sourceMode, setSourceMode] = useState("live");
  const [allowAutoFallback, setAllowAutoFallback] = useState(true);
  const [fallbackDemo, setFallbackDemo] = useState(false);
  const [donnees, setDonnees] = useState(null);
  const [indexHeure, setIndexHeure] = useState(0);
  const [lectureActive, setLectureActive] = useState(false);
  const [vitesseIdx, setVitesseIdx] = useState(1);
  const [tooltip, setTooltip] = useState(null);
  const [chargement, setChargement] = useState(true);
  const [erreur, setErreur] = useState(null);

  // Couches
  const [showHeatmap, setShowHeatmap] = useState(true);
  const [showCellules, setShowCellules] = useState(true);
  const [showLabels, setShowLabels] = useState(true);
  const [showAtc, setShowAtc] = useState(true);
  const [showRadar, setShowRadar] = useState(false);
  const [radarInfo, setRadarInfo] = useState(null);
  const [radarError, setRadarError] = useState(null);
  const [secteursAtc, setSecteursAtc] = useState(null);

  // Sélection & centrage
  const [selectedCell, setSelectedCell] = useState(null);
  const [focusTarget, setFocusTarget] = useState(null);
  const [consensus, setConsensus] = useState(null);
  const [consensusLoading, setConsensusLoading] = useState(false);
  const [consensusError, setConsensusError] = useState(null);

  // Recherche Photon
  const [query, setQuery] = useState("");
  const [resultatsLieu, setResultatsLieu] = useState([]);
  const [rechercheEnCours, setRechercheEnCours] = useState(false);

  // Chargement JSON (Temps réel ou Démo 24 août, avec repli auto sur Démo si vide/absent)
  useEffect(() => {
    const controller = new AbortController();
    const url =
      sourceMode === "demo" ? "demo_24aout.json" : "previsions_orages.json";

    fetch(url, { signal: controller.signal })
      .then((res) => {
        if (!res.ok) throw new Error("Fichier prévisions introuvable");
        return res.json();
      })
      .then((data) => {
        const prepared = preparerDonnees(data);
        if (
          sourceMode === "live" &&
          allowAutoFallback &&
          (prepared.donnees.previsions.length === 0 ||
            prepared.totalCellules === 0)
        ) {
          return fetch("demo_24aout.json", { signal: controller.signal })
            .then((r) => {
              if (!r.ok) throw new Error("Démo 24/08 introuvable");
              return r.json();
            })
            .then((demoData) => {
              const demoPrepared = preparerDonnees(demoData);
              setSourceMode("demo");
              setFallbackDemo(true);
              setDonnees(demoPrepared.donnees);
              setIndexHeure(demoPrepared.indexInit);
              setChargement(false);
            });
        }
        setDonnees(prepared.donnees);
        setIndexHeure(prepared.indexInit);
        setChargement(false);
        return undefined;
      })
      .catch((err) => {
        if (err.name === "AbortError") return undefined;
        if (sourceMode === "live" && allowAutoFallback) {
          return fetch("demo_24aout.json", { signal: controller.signal })
            .then((r) => {
              if (!r.ok) throw new Error(err.message);
              return r.json();
            })
            .then((demoData) => {
              const demoPrepared = preparerDonnees(demoData);
              setSourceMode("demo");
              setFallbackDemo(true);
              setDonnees(demoPrepared.donnees);
              setIndexHeure(demoPrepared.indexInit);
              setChargement(false);
            })
            .catch((e2) => {
              if (e2.name !== "AbortError") {
                setErreur(e2.message);
                setChargement(false);
              }
            });
        }
        setErreur(err.message);
        setChargement(false);
        return undefined;
      });

    return () => controller.abort();
  }, [sourceMode, allowAutoFallback]);

  // Chargement des limites ACC / secteurs ATC européens
  useEffect(() => {
    const controller = new AbortController();
    fetch("secteurs_atc.geojson", { signal: controller.signal })
      .then((r) => (r.ok ? r.json() : null))
      .then((geo) => {
        if (geo) setSecteursAtc(geo);
      })
      .catch(() => {});
    return () => controller.abort();
  }, []);

  const previsions = useMemo(() => donnees?.previsions || [], [donnees]);

  // Boucle animation timeline
  useEffect(() => {
    if (!lectureActive || previsions.length <= 1) return undefined;
    const ms = VITESSES[vitesseIdx]?.ms ?? 700;
    const id = window.setInterval(() => {
      setIndexHeure((i) => (i >= previsions.length - 1 ? 0 : i + 1));
    }, ms);
    return () => window.clearInterval(id);
  }, [lectureActive, vitesseIdx, previsions.length]);

  // Radar RainViewer à la demande
  useEffect(() => {
    if (!showRadar) return undefined;
    const controller = new AbortController();
    chargerDernierRadarRainViewer(controller.signal)
      .then((info) => {
        setRadarError(null);
        setRadarInfo(info);
      })
      .catch((err) => {
        if (err.name !== "AbortError") {
          setRadarError("Radar indisponible");
        }
      });
    return () => controller.abort();
  }, [showRadar]);

  // Recherche Photon debounced (350 ms)
  useEffect(() => {
    const q = query.trim();
    if (q.length < 2) return undefined;
    const controller = new AbortController();
    const timer = window.setTimeout(() => {
      setRechercheEnCours(true);
      rechercherLieuPhoton(q, controller.signal)
        .then((res) => {
          setResultatsLieu(res);
          setRechercheEnCours(false);
        })
        .catch((err) => {
          if (err.name !== "AbortError") {
            setResultatsLieu([]);
            setRechercheEnCours(false);
          }
        });
    }, 350);

    return () => {
      window.clearTimeout(timer);
      controller.abort();
    };
  }, [query]);

  // Consensus multi-modèles Open-Meteo aligné sur l'échéance sélectionnée
  const selectedLat = selectedCell?.lat_centre ?? null;
  const selectedLon = selectedCell?.lon_centre ?? null;
  const selectedId = selectedCell?.id ?? null;

  useEffect(() => {
    if (!selectedId || selectedLat === null || selectedLon === null) return undefined;
    const controller = new AbortController();
    const curPrev = previsions[Math.min(indexHeure, Math.max(0, previsions.length - 1))];
    const curRef = donnees ? new Date(donnees.heure_reference || donnees.genere_le) : null;
    const validiteTarget =
      curPrev?.validite_utc ||
      (curRef && curPrev
        ? new Date(curRef.getTime() + Number(curPrev.heure) * 3600000).toISOString()
        : null);

    chargerConsensusOpenMeteo(
      selectedLat,
      selectedLon,
      validiteTarget,
      controller.signal
    )
      .then((res) => {
        setConsensusError(null);
        setConsensus(res);
        setConsensusLoading(false);
      })
      .catch((err) => {
        if (err.name !== "AbortError") {
          setConsensusError("Impossible de charger Open-Meteo");
          setConsensusLoading(false);
        }
      });

    return () => controller.abort();
  }, [selectedId, selectedLat, selectedLon, indexHeure, previsions, donnees]);

  const handleSelectCell = useCallback((cell) => {
    setSelectedCell(cell);
    setConsensusLoading(true);
    setConsensusError(null);
    setFocusTarget((prev) => ({
      lon: cell.lon_centre,
      lat: cell.lat_centre,
      zoom: 7.5,
      seq: (prev?.seq ?? 0) + 1,
    }));
  }, []);

  const handleClearSelection = useCallback(() => {
    setSelectedCell(null);
    setConsensus(null);
    setConsensusError(null);
    setConsensusLoading(false);
  }, []);

  const handleQueryChange = (val) => {
    setQuery(val);
    if (val.trim().length < 2) {
      setResultatsLieu([]);
      setRechercheEnCours(false);
    }
  };

  const handleToggleRadar = (checked) => {
    setShowRadar(checked);
    setRadarError(null);
  };

  const handleChangeSourceMode = (mode) => {
    if (mode === sourceMode) return;
    setAllowAutoFallback(false);
    setLectureActive(false);
    setChargement(true);
    setErreur(null);
    setFallbackDemo(false);
    setSelectedCell(null);
    setConsensus(null);
    setConsensusError(null);
    setConsensusLoading(false);
    setSourceMode(mode);
  };

  const handleSelectLieu = (lieu) => {
    setFocusTarget((prev) => ({
      lon: lieu.lon,
      lat: lieu.lat,
      zoom: 8.5,
      seq: (prev?.seq ?? 0) + 1,
    }));
    setQuery("");
    setResultatsLieu([]);
  };

  const accFeatures = useMemo(
    () =>
      (secteursAtc?.features || []).filter(
        (f) => f.properties?.type_espace === "ACC"
      ),
    [secteursAtc]
  );

  const indexSur =
    previsions.length > 0 ? Math.min(indexHeure, previsions.length - 1) : 0;
  const donneesCourantes = previsions[indexSur] || null;

  const cellulesActuelles = useMemo(() => {
    const raw = donneesCourantes?.cellules ?? [];
    if (!accFeatures.length) return raw;
    return raw.map((c) => ({
      ...c,
      secteurs_atc: c.secteurs_atc || detecterAccsCellule(c, accFeatures),
    }));
  }, [donneesCourantes, accFeatures]);

  if (chargement) {
    return (
      <div className="etat-plein-ecran">
        <div className="carte-statut">Initialisation du centre de veille convective…</div>
      </div>
    );
  }

  if (erreur || !donnees) {
    return (
      <div className="etat-plein-ecran">
        <div className="carte-statut erreur">
          Erreur : {erreur || "Données indisponibles"}
        </div>
      </div>
    );
  }

  const heureRef = new Date(donnees.heure_reference || donnees.genere_le);
  const ageHeures = donnees.ageHeures ?? 0;
  const donneesPerimees = ageHeures > 12;

  const aucunePrevision = previsions.length === 0;
  const echeanceCourante = donneesCourantes ? Number(donneesCourantes.heure) : 0;
  const pointsActuels = donneesCourantes?.points ?? [];
  const htopDisponible = donneesCourantes?.htop_disponible !== false;

  const heureAffichee = donneesCourantes?.validite_utc
    ? new Date(donneesCourantes.validite_utc)
    : new Date(heureRef.getTime() + echeanceCourante * 3600000);

  const echeanceManquante =
    Array.isArray(donnees.echeances_manquantes) &&
    donnees.echeances_manquantes.map(Number).includes(echeanceCourante);

  const changerHeure = (nouvelIndex) => {
    setLectureActive(false);
    setIndexHeure(Number(nouvelIndex));
  };

  const tooltipStyle = tooltip
    ? {
        left: Math.min(
          Math.max(12, (tooltip.x ?? 20) + 16),
          (typeof window !== "undefined" ? window.innerWidth : 1200) - 250
        ),
        top: Math.min(
          Math.max(12, (tooltip.y ?? 100) - 12),
          (typeof window !== "undefined" ? window.innerHeight : 800) - 180
        ),
      }
    : undefined;

  return (
    <div className="app-shell">
      <CarteMeteo
        points={pointsActuels}
        cellules={cellulesActuelles}
        secteursAtc={secteursAtc}
        showHeatmap={showHeatmap}
        showCellules={showCellules}
        showLabels={showLabels}
        showAtc={showAtc}
        showRadar={showRadar}
        radarTileUrl={radarInfo?.tileUrl || null}
        selectedCellId={selectedCell?.id || null}
        focusTarget={focusTarget}
        onSurvol={setTooltip}
        onCellSelect={handleSelectCell}
      />

      {/* Bandeau haut gauche : Statut modèle + Recherche Photon */}
      <header className="hud-top-left">
        <div className="glass-panel titre-app">
          <div className="titre-row">
            <span className={`status-led ${sourceMode === "demo" ? "demo" : ""}`} />
            <h1>ORAGE CONTROL</h1>
            {sourceMode === "demo" ? (
              <span className="badge-demo">DÉMO 24/08</span>
            ) : (
              <span className="run-badge">RUN {donnees.run_modele || "N/A"}</span>
            )}
          </div>
          <p className="titre-meta">
            {donnees.source || "ICON-EU"} · {formaterDateTU(heureRef)}{" "}
            {formaterTU(heureRef)}
          </p>
          <div className="mode-switch" role="group" aria-label="Source de données">
            <button
              type="button"
              className={sourceMode === "live" ? "active" : ""}
              onClick={() => handleChangeSourceMode("live")}
            >
              Temps réel
            </button>
            <button
              type="button"
              className={sourceMode === "demo" ? "active" : ""}
              onClick={() => handleChangeSourceMode("demo")}
            >
              Démo 24 août
            </button>
          </div>
          {sourceMode === "demo" && fallbackDemo && (
            <div className="info-demo">
              Aucune cellule temps réel — bascule sur la démo du 24/08
            </div>
          )}
          {sourceMode === "live" && donneesPerimees && (
            <div className="alerte-perimee">
              Run archivé ({Math.round(ageHeures)} h) — relancer{" "}
              <code>generer_meteo.py</code> pour le temps réel
            </div>
          )}
          {!htopDisponible && (
            <div className="alerte-degradee">
              Mode dégradé : sans déclencheur convectif (CAPE/CIN seuls)
            </div>
          )}
        </div>

        <div className="glass-panel search-box">
          <input
            type="search"
            value={query}
            onChange={(e) => handleQueryChange(e.target.value)}
            placeholder="Rechercher une ville, un secteur (OSM)…"
            aria-label="Rechercher un lieu"
          />
          {rechercheEnCours && <span className="search-spin">…</span>}
          {resultatsLieu.length > 0 && (
            <ul className="search-results">
              {resultatsLieu.map((lieu) => (
                <li key={lieu.id}>
                  <button type="button" onClick={() => handleSelectLieu(lieu)}>
                    <strong>{lieu.nom}</strong>
                    {lieu.contexte && <span>{lieu.contexte}</span>}
                  </button>
                </li>
              ))}
            </ul>
          )}
        </div>
      </header>

      {/* Panneau haut droite : Couches & Légende complète */}
      <section className="glass-panel legende">
        <div className="legende-section">
          <h3>Couches</h3>
          <div className="layer-toggles">
            <label className="toggle-pill">
              <input
                type="checkbox"
                checked={showHeatmap}
                onChange={(e) => setShowHeatmap(e.target.checked)}
              />
              <span>Nappe CAPE</span>
            </label>
            <label className="toggle-pill">
              <input
                type="checkbox"
                checked={showCellules}
                onChange={(e) => setShowCellules(e.target.checked)}
              />
              <span>Cellules CB</span>
            </label>
            <label className={`toggle-pill ${!showCellules ? "disabled" : ""}`}>
              <input
                type="checkbox"
                checked={showLabels}
                disabled={!showCellules}
                onChange={(e) => setShowLabels(e.target.checked)}
              />
              <span>Sommets FL</span>
            </label>
            <label className="toggle-pill">
              <input
                type="checkbox"
                checked={showAtc}
                onChange={(e) => setShowAtc(e.target.checked)}
              />
              <span>LFEE ACC</span>
            </label>
            <label className="toggle-pill">
              <input
                type="checkbox"
                checked={showRadar}
                onChange={(e) => handleToggleRadar(e.target.checked)}
              />
              <span>Radar pluie</span>
            </label>
          </div>
          {showRadar && (
            <div className="radar-note">
              {radarError ? (
                <span className="radar-err">{radarError}</span>
              ) : radarInfo?.timestamp ? (
                <span>
                  RainViewer ·{" "}
                  {formaterTU(new Date(radarInfo.timestamp * 1000))}
                </span>
              ) : (
                <span>Chargement radar…</span>
              )}
            </div>
          )}
        </div>

        <div className="legende-section">
          <h3>CAPE (J/kg)</h3>
          <div className="cape-gradient-bar" />
          <div className="cape-scale">
            <span>500</span>
            <span>1500</span>
            <span>2500+</span>
          </div>
        </div>

        <div className="legende-section">
          <h3>Cellules CB</h3>
          <div className="legende-chips">
            <span>
              <i className="dot" style={{ background: "#facc15" }} /> Éparse &lt;40%
            </span>
            <span>
              <i className="dot" style={{ background: "#fb923c" }} /> Moy. 40–75%
            </span>
            <span>
              <i className="dot" style={{ background: "#e879f9" }} /> Forte ≥75%
            </span>
          </div>
          <div className="legende-trends">
            <span>
              <i className="t-ico dev">↗</i> En dév.
            </span>
            <span>
              <i className="t-ico stable">→</i> Stable
            </span>
            <span>
              <i className="t-ico dissip">↘</i> Dissip.
            </span>
            <span>
              <i className="t-ico nouv">●</i> Nouv.
            </span>
          </div>
        </div>
      </section>

      {/* Tooltip flottant suivant le curseur */}
      {tooltip && (
        <div className="glass-panel tooltip-meteo" style={tooltipStyle}>
          {tooltip.type === "cellule" ? (
            <>
              <div className="tooltip-head">
                <strong>FL{tooltip.top_cb_fl_max}</strong>
                <span>{tooltip.classe_sommet}</span>
              </div>
              {tooltip.secteurs_atc_str && (
                <div className="tooltip-atc">ACC : {tooltip.secteurs_atc_str}</div>
              )}
              <div>
                Couverture : <strong>{tooltip.couverture_pct}%</strong> (
                {tooltip.classe_couverture})
              </div>
              <div>
                Tendance : {tooltip.tendance.replace("_", " ")}
                {tooltip.vitesse_kmh >= 0 &&
                  ` · ${tooltip.vitesse_kmh} km/h (${tooltip.cap_deg}°)`}
              </div>
              <div>CAPE max : {tooltip.cape_max} J/kg</div>
              {tooltip.nb_modeles_eval > 0 && (
                <div className={`tooltip-conf conf-${tooltip.confiance || "faible"}`}>
                  Confiance : {tooltip.score_modeles}/{tooltip.nb_modeles_eval} modèles
                  {tooltip.arome_confirme === 1 ? " · AROME ✓" : ""}
                </div>
              )}
              <div className="tooltip-sub">
                {tooltip.nb_points} pts · Cliquer pour consensus
              </div>
            </>
          ) : (
            <>
              <div
                className="risque"
                style={{
                  color: `rgb(${couleurCAPE(tooltip.cape).slice(0, 3).join(",")})`,
                }}
              >
                {texteRisque(tooltip.cape)}
              </div>
              <div>CAPE : {tooltip.cape} J/kg</div>
              <div>Top CB estimé : FL{tooltip.top_cb}</div>
              <div className="tooltip-sub">Modèle : {tooltip.modele}</div>
            </>
          )}
        </div>
      )}

      {/* Panneau latéral droit : Cellules + Consensus multi-modèles */}
      <div className="panneau-wrapper">
        <PanneauCellules
          cellules={cellulesActuelles}
          selectedCell={selectedCell}
          consensus={consensus}
          consensusLoading={consensusLoading}
          consensusError={consensusError}
          onCellClick={handleSelectCell}
          onClearSelection={handleClearSelection}
        />
      </div>

      {/* Timeline salle de contrôle en bas */}
      <div className="glass-panel timeline">
        {aucunePrevision ? (
          <div className="timeline-label" style={{ marginBottom: 0 }}>
            <span>Réf. {formaterTU(heureRef)} · 0 pt / 0 cell.</span>
            <span className="heure-actuelle">
              Aucune cellule convective détectée sur H+0..H+18 (temps calme)
            </span>
            <span>{donnees.run_modele || "N/A"}</span>
          </div>
        ) : (
          <>
            <div className="timeline-label">
              <span>
                Réf. {formaterTU(heureRef)} · {pointsActuels.length} pts /{" "}
                {cellulesActuelles.length} cell.
              </span>
              <span className="heure-actuelle">
                {formaterJourTU(heureAffichee)} {formaterTU(heureAffichee)} (H+
                {echeanceCourante})
                {echeanceManquante && (
                  <span className="warn-inline"> — données partielles</span>
                )}
              </span>
              <span>H+{previsions[previsions.length - 1]?.heure}</span>
            </div>

            <div className="timeline-controls">
              <button
                type="button"
                className={`btn-play ${lectureActive ? "active" : ""}`}
                onClick={() => setLectureActive((a) => !a)}
                aria-label={
                  lectureActive
                    ? "Mettre l'animation en pause"
                    : "Lancer l'animation"
                }
              >
                {lectureActive ? "⏸" : "▶"}
              </button>

              <button
                type="button"
                className="btn-speed"
                onClick={() => setVitesseIdx((v) => (v + 1) % VITESSES.length)}
                title="Vitesse d'animation"
              >
                {VITESSES[vitesseIdx].label}
              </button>

              <input
                type="range"
                min={0}
                max={previsions.length - 1}
                value={indexSur}
                onChange={(e) => changerHeure(e.target.value)}
                aria-label="Sélectionner l'échéance"
              />
            </div>

            <div className="timeline-ticks">
              {previsions.map((p, idx) => (
                <button
                  key={p.heure}
                  type="button"
                  className={`tick-btn ${idx === indexSur ? "active" : ""}`}
                  onClick={() => changerHeure(idx)}
                >
                  +{p.heure}h
                </button>
              ))}
            </div>
          </>
        )}
      </div>
    </div>
  );
}
