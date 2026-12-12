import { useState } from "react";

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
                {selectedCell.lon_centre.toFixed(2)}°E · Open-Meteo 24h
              </div>

              {consensusLoading && (
                <div className="consensus-etat">Interrogation des modèles…</div>
              )}
              {consensusError && (
                <div className="consensus-etat erreur">{consensusError}</div>
              )}
              {!consensusLoading && !consensusError && consensus && (
                <div className="consensus-grid">
                  <div className="consensus-row head">
                    <span>Modèle</span>
                    <span>CAPE</span>
                    <span>Pluie</span>
                    <span>Raf.</span>
                  </div>
                  {consensus.map((row) => (
                    <div key={row.modele} className="consensus-row">
                      <span className="c-mod">{row.modele}</span>
                      <span>
                        {row.capeMax !== null ? `${row.capeMax}` : "—"}
                      </span>
                      <span>
                        {row.pluieMaxMm !== null ? `${row.pluieMaxMm}mm` : "—"}
                      </span>
                      <span>
                        {row.rafaleMaxKmh !== null
                          ? `${row.rafaleMaxKmh}km/h`
                          : "—"}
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
                      <span className={`cell-tendance tend-${cell.tendance}`}>
                        {iconeTendance(cell.tendance)}{" "}
                        {LIBELLES_TENDANCE[cell.tendance] || cell.tendance}
                      </span>
                    </div>
                    <div className="cellule-meta">
                      <span>CAPE {cell.cape_max} J/kg</span>
                      <span>Couv. {cell.couverture_pct}%</span>
                      <span>{cell.nb_points} pts</span>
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
