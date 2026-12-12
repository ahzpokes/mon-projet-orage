import { useState } from "react";
import { formaterTU } from "./utils/meteo";

const ORDRE_COUVERTURE = { forte: 3, moyenne: 2, eparse: 1 };
const ORDRE_TENDANCE = {
  en_developpement: 4,
  stable: 3,
  en_dissipation: 2,
  nouveau: 1,
};

const LIBELLES_TENDANCE = {
  en_developpement: "En dév.",
  stable: "Stable",
  en_dissipation: "Dissipation",
  nouveau: "Nouvelle",
};

function badgeCouleur(couv) {
  if (couv === "forte") return "#e879f9";
  if (couv === "moyenne") return "#fb923c";
  if (couv === "eparse") return "#facc15";
  return "#94a3b8";
}

function iconeTendance(tend) {
  if (tend === "en_developpement") return "↗";
  if (tend === "stable") return "→";
  if (tend === "en_dissipation") return "↘";
  return "●";
}

export default function PanneauCellules({
  cellules = [],
  selectedCell = null,
  consensus = null,
  consensusLoading = false,
  consensusError = null,
  onCellClick,
  onClearSelection,
}) {
  const [ouvert, setOuvert] = useState(true);

  const triees = [...cellules].sort((a, b) => {
    const diffCouv =
      (ORDRE_COUVERTURE[b.classe_couverture] || 0) -
      (ORDRE_COUVERTURE[a.classe_couverture] || 0);
    if (diffCouv !== 0) return diffCouv;
    const diffTend =
      (ORDRE_TENDANCE[b.tendance] || 0) - (ORDRE_TENDANCE[a.tendance] || 0);
    if (diffTend !== 0) return diffTend;
    return (b.top_cb_fl_max || 0) - (a.top_cb_fl_max || 0);
  });

  const consensusLabel = consensus?.isHistorical
    ? `Archive Open-Meteo · ${formaterTU(new Date(`${consensus.exactTime}Z`))}`
    : consensus?.exactTime
    ? `Échéance exacte · ${formaterTU(new Date(`${consensus.exactTime}Z`))}`
    : consensus?.isFallback24h
    ? "Démo archivée · Aperçu 24h actuelles"
    : "Open-Meteo";

  return (
    <aside className={`panneau-cellules ${ouvert ? "" : "replie"}`}>
      <div className="panneau-header">
        <div className="panneau-titre-wrap">
          <span className="panneau-dot" />
          <h4>Cellules CB</h4>
          <span className="panneau-count">{cellules.length}</span>
        </div>
        <button
          type="button"
          className="btn-icon"
          onClick={() => setOuvert((v) => !v)}
          aria-label={ouvert ? "Replier le panneau" : "Déplier le panneau"}
        >
          {ouvert ? "−" : "+"}
        </button>
      </div>

      {ouvert && (
        <>
          {selectedCell && (
            <div className="consensus-box">
              <div className="consensus-head">
                <span>
                  Consensus · <strong>FL{selectedCell.top_cb_fl_max}</strong>
                  {selectedCell.secteurs_atc?.length > 0 && (
                    <span className="atc-pill">
                      {selectedCell.secteurs_atc.join(" · ")}
                    </span>
                  )}
                </span>
                <button
                  type="button"
                  className="btn-close-mini"
                  onClick={onClearSelection}
                  title="Fermer la sélection"
                >
                  ×
                </button>
              </div>
              <div className="consensus-sub">
                {selectedCell.lat_centre.toFixed(2)}°N,{" "}
                {selectedCell.lon_centre.toFixed(2)}°E
                {Number.isFinite(selectedCell.vitesse_kmh) &&
                  ` · ${selectedCell.vitesse_kmh} km/h (${selectedCell.cap_deg}°)`}
              </div>
              <div className="consensus-time">{consensusLabel}</div>

              {consensusLoading && (
                <div className="consensus-etat">Interrogation des modèles…</div>
              )}
              {consensusError && (
                <div className="consensus-etat erreur">{consensusError}</div>
              )}
              {!consensusLoading && !consensusError && consensus?.rows && (
                <div className="consensus-grid">
                  <div className="consensus-row head">
                    <span>Modèle</span>
                    <span>CAPE</span>
                    <span>Pluie</span>
                    <span>Raf.</span>
                  </div>
                  {consensus.rows.map((row) => (
                    <div key={row.modele} className="consensus-row">
                      <span className="c-mod">{row.modele}</span>
                      <span>{row.cape !== null ? `${row.cape}` : "—"}</span>
                      <span>
                        {row.pluieMm !== null ? `${row.pluieMm}mm` : "—"}
                      </span>
                      <span>
                        {row.rafaleKmh !== null ? `${row.rafaleKmh}km/h` : "—"}
                      </span>
                    </div>
                  ))}
                </div>
              )}
            </div>
          )}

          {triees.length === 0 ? (
            <div className="panneau-vide">
              Aucune cellule convective sur cette échéance
            </div>
          ) : (
            <div className="liste-cellules">
              {triees.map((cell) => {
                const estActive = selectedCell?.id === cell.id;
                const couleur = badgeCouleur(cell.classe_couverture);
                return (
                  <button
                    key={cell.id}
                    type="button"
                    className={`cellule-card ${estActive ? "active" : ""}`}
                    onClick={() => onCellClick && onCellClick(cell)}
                    style={{ borderLeftColor: couleur }}
                  >
                    <div className="cellule-top">
                      <span className="cell-fl">FL{cell.top_cb_fl_max}</span>
                      <span
                        className="cell-badge"
                        style={{ backgroundColor: couleur }}
                      >
                        {cell.classe_couverture}
                      </span>
                      {cell.secteurs_atc?.length > 0 && (
                        <span className="cell-atc">
                          {cell.secteurs_atc.slice(0, 2).join("/")}
                        </span>
                      )}
                      {cell.nb_modeles_eval > 0 && (
                        <span
                          className={`cell-conf conf-${cell.confiance || "faible"}`}
                          title="Accord multi-modèles (AROME / ICON-D2 / ARPEGE / ECMWF)"
                        >
                          {cell.arome_confirme === true ? "AROME ✓ " : ""}
                          {cell.score_modeles}/{cell.nb_modeles_eval}
                        </span>
                      )}
                      <span className={`cell-tendance tend-${cell.tendance}`}>
                        {iconeTendance(cell.tendance)}{" "}
                        {LIBELLES_TENDANCE[cell.tendance] || cell.tendance}
                      </span>
                    </div>
                    <div className="cellule-meta">
                      <span>CAPE {cell.cape_max} J/kg</span>
                      <span>Couv. {cell.couverture_pct}%</span>
                      <span>
                        {Number.isFinite(cell.vitesse_kmh)
                          ? `${cell.vitesse_kmh} km/h`
                          : `${cell.nb_points} pts`}
                      </span>
                    </div>
                  </button>
                );
              })}
            </div>
          )}
        </>
      )}
    </aside>
  );
}
