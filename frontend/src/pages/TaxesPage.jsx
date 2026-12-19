import React, {useCallback, useEffect, useState} from "react";
import {useOutletContext} from "react-router-dom";
import {Receipt} from "lucide-react";
import {getTaxes, getTaxEvents, getTaxDisposals} from "../api/taxes";
import SettleTaxesModal from "../components/SettleTaxesModal";

const PAGE_SIZE = 25;

const fmt = (value) =>
    Number(value ?? 0).toLocaleString(undefined, { minimumFractionDigits: 2, maximumFractionDigits: 2 });
const eur = (value) => (value === null || value === undefined ? "—" : `€${fmt(value)}`);
const usd = (value) => (value === null || value === undefined ? "—" : `$${fmt(value)}`);
// Jour local (AAAA-MM-JJ) : l'API renvoie de l'UTC avec fuseau ; couper la chaîne donnerait le jour UTC
const day = (iso) => {
    if (!iso) return "—";
    const date = new Date(iso);
    if (Number.isNaN(date.getTime())) return String(iso).slice(0, 10);
    const pad = (n) => String(n).padStart(2, "0");

    return `${date.getFullYear()}-${pad(date.getMonth() + 1)}-${pad(date.getDate())}`;
};

const cardStyle = {
    backgroundColor: "#131b2e",
    border: "1px solid #1e293b",
    borderRadius: "12px",
    padding: "20px",
    boxShadow: "0 4px 12px rgba(0,0,0,0.2)"
};
const labelStyle = { fontSize: "13px", color: "#94a3b8", fontWeight: "500", marginBottom: "10px" };
const bigStyle = { fontSize: "24px", fontWeight: "700", color: "#f8fafc" };
const thStyle = { textAlign: "left", fontSize: "11px", textTransform: "uppercase", color: "#64748b", padding: "8px 10px", letterSpacing: "0.05em" };
const tdStyle = { padding: "8px 10px", fontSize: "13px", color: "#cbd5e1", borderTop: "1px solid #1e293b" };
const inputStyle = { padding: "8px 10px", backgroundColor: "#1a233d", border: "1px solid #2a3a5e", borderRadius: "8px", color: "#f8fafc", fontSize: "13px" };
const buttonStyle = { padding: "8px 14px", backgroundColor: "#1a233d", color: "#94a3b8", border: "1px solid #2a3a5e", borderRadius: "8px", fontSize: "13px", fontWeight: "600", cursor: "pointer" };

function Section({ title, children }) {
    return (
        <section style={{ ...cardStyle, marginBottom: "24px" }}>
            <h3 style={{ margin: "0 0 14px 0", fontSize: "16px", color: "#f8fafc" }}>{title}</h3>
            {children}
        </section>
    );
}

// Une barre proportionnelle à value / max, sans bibliothèque de graphiques
function Bar({ value, max, color = "#2962ff" }) {
    const pct = max > 0 ? Math.max(0, Math.min(100, (Math.abs(value) / max) * 100)) : 0;

    return (
        <div style={{ height: "6px", backgroundColor: "#1a233d", borderRadius: "3px", minWidth: "80px" }}>
            <div data-testid="bar" style={{ width: `${pct}%`, height: "100%", backgroundColor: color, borderRadius: "3px" }} />
        </div>
    );
}

export default function TaxesPage({ profileId }) {
    const { refreshProfile, openProfileSettings } = useOutletContext() ?? {};
    const [taxes, setTaxes] = useState(null);
    const [loadError, setLoadError] = useState(null);
    const [events, setEvents] = useState({ total: 0, items: [] });
    const [disposals, setDisposals] = useState([]);
    const [yearFilter, setYearFilter] = useState("");
    const [typeFilter, setTypeFilter] = useState("");
    const [assetFilter, setAssetFilter] = useState("");
    const [offset, setOffset] = useState(0);
    const [showSettle, setShowSettle] = useState(false);
    const [toast, setToast] = useState(null);

    const loadTaxes = useCallback(async () => {
        try {
            setTaxes(await getTaxes(profileId));
            setLoadError(null);
        } catch (err) {
            setLoadError(err.message);
        }
    }, [profileId]);

    const loadEvents = useCallback(async () => {
        try {
            setEvents(await getTaxEvents(profileId, { year: yearFilter, type: typeFilter, asset: assetFilter.trim(), limit: PAGE_SIZE, offset }));
        } catch (err) {
            console.error("Erreur lors du chargement du registre des taxes:", err);
        }
    }, [profileId, yearFilter, typeFilter, assetFilter, offset]);

    const loadDisposals = useCallback(async () => {
        try {
            const data = await getTaxDisposals(profileId, yearFilter);
            setDisposals(data?.items ?? []);
        } catch (err) {
            console.error("Erreur lors du chargement des cessions:", err);
        }
    }, [profileId, yearFilter]);

    useEffect(() => { loadTaxes(); }, [loadTaxes]);
    useEffect(() => { loadEvents(); }, [loadEvents]);
    useEffect(() => { loadDisposals(); }, [loadDisposals]);

    useEffect(() => {
        if (!toast) return undefined;
        const id = setTimeout(() => setToast(null), 6000);

        return () => clearTimeout(id);
    }, [toast]);

    const refreshAll = () => {
        loadTaxes();
        loadEvents();
        loadDisposals();
        if (refreshProfile) refreshProfile();
    };

    const handleSettled = (result) => {
        setShowSettle(false);
        const verb = result.direction === "receive" ? "Credit received" : "Taxes paid";
        setToast(`${verb}: €${fmt(result.amount_eur)} ($${fmt(result.amount_usd)})${result.already_processed ? " (already processed)" : ""}`);
        refreshAll();
    };

    if (loadError && !taxes) {
        return <div style={{ color: "#ff3d00", padding: "40px", textAlign: "center" }}>Error: {loadError}</div>;
    }
    if (!taxes) {
        return <div style={{ color: "#94a3b8", padding: "40px", textAlign: "center" }}>Loading taxes...</div>;
    }

    const outstanding = taxes.outstanding_eur ?? 0;
    const isCredit = outstanding < 0;
    const taxesOff = !taxes.tax_regime;
    const currentYear = new Date().getFullYear();
    const years = taxes.years ?? [];
    const byYear = taxes.by_year ?? [];
    const byAsset = taxes.by_asset ?? [];
    const byType = Object.entries(taxes.by_type ?? {});
    const yearData = years.find(y => y.year === currentYear);
    const bookedThisYear = byYear.find(y => y.year === currentYear)?.booked_eur ?? 0;
    const settlements = taxes.settlements ?? [];
    const maxType = Math.max(0, ...byType.map(([, v]) => Math.abs(v)));
    const maxYear = Math.max(0, ...byYear.map(y => Math.abs(y.booked_eur)));
    const maxAsset = Math.max(0, ...byAsset.map(a => Math.abs(a.booked_eur)));

    const eventTypes = Array.from(new Set([...byType.map(([t]) => t), "SETTLEMENT"]));
    const yearOptions = Array.from(new Set([currentYear, ...byYear.map(y => y.year)])).sort((a, b) => b - a);
    const page = Math.floor(offset / PAGE_SIZE) + 1;
    const pages = Math.max(1, Math.ceil((events.total ?? 0) / PAGE_SIZE));

    const resetPage = (setter) => (e) => { setter(e.target.value); setOffset(0); };

    return (
        <div>
            <h2 style={{ margin: "0 0 20px 0", fontSize: "22px", color: "#f8fafc", display: "flex", alignItems: "center", gap: "10px" }}>
                <Receipt size={22} color="#38bdf8" /> Taxes
            </h2>

            {taxesOff && outstanding === 0 && (
                <div style={{ ...cardStyle, marginBottom: "24px", backgroundColor: "#0f1626", color: "#94a3b8", fontSize: "14px" }}>
                    Belgian taxes are turned off for this profile.{" "}
                    <button
                        onClick={() => openProfileSettings && openProfileSettings()}
                        style={{ background: "none", border: "none", color: "#38bdf8", cursor: "pointer", textDecoration: "underline", fontSize: "14px", padding: 0 }}
                    >
                        Edit the profile to turn them on
                    </button>
                </div>
            )}

            {/* 1. Summary cards */}
            <div style={{ display: "grid", gridTemplateColumns: "repeat(auto-fit, minmax(220px, 1fr))", gap: "20px", marginBottom: "24px" }}>
                <div style={cardStyle}>
                    <div style={labelStyle}>{isCredit ? "Credit" : "Outstanding"}</div>
                    <div className="mono" style={{ ...bigStyle, color: isCredit ? "#00c853" : (outstanding > 0 ? "#ff9800" : "#f8fafc") }}>
                        {isCredit ? `${eur(Math.abs(outstanding))} in your favour` : eur(outstanding)}
                    </div>
                    <div style={{ fontSize: "13px", color: "#94a3b8", margin: "6px 0 12px 0" }}>
                        {taxes.outstanding_usd !== null && taxes.outstanding_usd !== undefined ? usd(Math.abs(taxes.outstanding_usd)) : "rate unknown"}
                    </div>
                    {outstanding !== 0 && (
                        <button
                            onClick={() => setShowSettle(true)}
                            style={{ padding: "10px 16px", backgroundColor: "#00c853", color: "#fff", border: "none", borderRadius: "8px", fontWeight: "600", cursor: "pointer" }}
                        >
                            {isCredit ? "Receive credit" : "Settle"}
                        </button>
                    )}
                </div>
                <div style={cardStyle}>
                    <div style={labelStyle}>Booked this year</div>
                    <div className="mono" style={bigStyle}>{eur(bookedThisYear)}</div>
                </div>
                <div style={cardStyle}>
                    <div style={labelStyle}>Settled (all time)</div>
                    <div className="mono" style={bigStyle}>{eur(taxes.settled_eur)}</div>
                </div>
                <div style={cardStyle}>
                    <div style={labelStyle}>Exemption remaining this year</div>
                    <div className="mono" style={bigStyle}>{yearData ? eur(yearData.exemption_remaining_eur) : "—"}</div>
                </div>
            </div>

            {/* 2. Breakdown */}
            <div style={{ display: "grid", gridTemplateColumns: "repeat(auto-fit, minmax(300px, 1fr))", gap: "20px", marginBottom: "24px" }}>
                <div style={cardStyle}>
                    <h3 style={{ margin: "0 0 10px 0", fontSize: "15px", color: "#f8fafc" }}>By tax</h3>
                    {byType.length === 0 ? <div style={{ color: "#64748b", fontSize: "13px" }}>Nothing booked yet.</div> : (
                        <table style={{ width: "100%", borderCollapse: "collapse" }}>
                            <tbody>
                                {byType.map(([type, value]) => (
                                    <tr key={type}>
                                        <td style={tdStyle}>{type}</td>
                                        <td style={{ ...tdStyle, width: "40%" }}><Bar value={value} max={maxType} /></td>
                                        <td className="mono" style={{ ...tdStyle, textAlign: "right" }}>{eur(value)}</td>
                                    </tr>
                                ))}
                            </tbody>
                        </table>
                    )}
                </div>

                <div style={cardStyle}>
                    <h3 style={{ margin: "0 0 10px 0", fontSize: "15px", color: "#f8fafc" }}>By year</h3>
                    {byYear.length === 0 ? <div style={{ color: "#64748b", fontSize: "13px" }}>Nothing booked yet.</div> : (
                        <table style={{ width: "100%", borderCollapse: "collapse" }}>
                            <thead>
                                <tr><th style={thStyle}>Year</th><th style={thStyle} /><th style={thStyle}>Booked</th><th style={thStyle}>Settled</th><th style={thStyle}>Due</th></tr>
                            </thead>
                            <tbody>
                                {byYear.map(y => (
                                    <tr key={y.year}>
                                        <td style={tdStyle}>{y.year}</td>
                                        <td style={{ ...tdStyle, width: "25%" }}><Bar value={y.booked_eur} max={maxYear} color="#ff9800" /></td>
                                        <td className="mono" style={tdStyle}>{eur(y.booked_eur)}</td>
                                        <td className="mono" style={tdStyle}>{eur(y.settled_eur)}</td>
                                        <td className="mono" style={tdStyle}>{eur(y.outstanding_eur)}</td>
                                    </tr>
                                ))}
                            </tbody>
                        </table>
                    )}
                </div>

                <div style={cardStyle}>
                    <h3 style={{ margin: "0 0 10px 0", fontSize: "15px", color: "#f8fafc" }}>Top assets</h3>
                    {byAsset.length === 0 ? <div style={{ color: "#64748b", fontSize: "13px" }}>No asset taxed yet.</div> : (
                        <table style={{ width: "100%", borderCollapse: "collapse" }}>
                            <tbody>
                                {byAsset.slice(0, 10).map(a => (
                                    <tr key={a.asset_id ?? a.symbol}>
                                        <td style={tdStyle}>{a.symbol}</td>
                                        <td style={{ ...tdStyle, width: "40%" }}><Bar value={a.booked_eur} max={maxAsset} color="#38bdf8" /></td>
                                        <td className="mono" style={{ ...tdStyle, textAlign: "right" }}>{eur(a.booked_eur)}</td>
                                    </tr>
                                ))}
                            </tbody>
                        </table>
                    )}
                </div>
            </div>

            {/* 3. Current year */}
            <Section title={`Current year (${currentYear})`}>
                {!yearData ? (
                    <div style={{ color: "#64748b", fontSize: "14px" }}>No capital gains data yet.</div>
                ) : (
                    <div style={{ display: "grid", gridTemplateColumns: "repeat(auto-fit, minmax(220px, 1fr))", gap: "12px", fontSize: "14px", color: "#cbd5e1" }}>
                        <div>Net gains: <strong className="mono">{eur(yearData.net_gain_eur)}</strong></div>
                        <div>Exemption used: <strong className="mono">{eur(yearData.exemption_used_eur)}</strong> of {eur(yearData.exemption_total_eur)}</div>
                        <div>Exemption remaining: <strong className="mono">{eur(yearData.exemption_remaining_eur)}</strong></div>
                        <div>Complementary pile: <strong className="mono">{eur(yearData.compl_available_eur)}</strong> available, {eur(yearData.compl_used_eur)} used</div>
                        <div>Capital gains tax due: <strong className="mono">{eur(yearData.cgt_due_eur)}</strong> ({eur(yearData.cgt_booked_eur)} booked)</div>
                        <div>Stock-exchange tax (TOB): <strong className="mono">{eur(yearData.tob_owed_eur)}</strong></div>
                    </div>
                )}
            </Section>

            {/* 4. Ledger */}
            <Section title="Ledger">
                <div style={{ display: "flex", gap: "10px", flexWrap: "wrap", marginBottom: "12px" }}>
                    <select aria-label="Year" value={yearFilter} onChange={resetPage(setYearFilter)} style={inputStyle}>
                        <option value="">All years</option>
                        {yearOptions.map(y => <option key={y} value={y}>{y}</option>)}
                    </select>
                    <select aria-label="Type" value={typeFilter} onChange={resetPage(setTypeFilter)} style={inputStyle}>
                        <option value="">All types</option>
                        {eventTypes.map(t => <option key={t} value={t}>{t}</option>)}
                    </select>
                    <input
                        aria-label="Asset"
                        placeholder="Asset (symbol)"
                        value={assetFilter}
                        onChange={resetPage(setAssetFilter)}
                        style={inputStyle}
                    />
                </div>
                <div style={{ overflowX: "auto" }}>
                    <table style={{ width: "100%", borderCollapse: "collapse" }}>
                        <thead>
                            <tr>
                                <th style={thStyle}>Date</th><th style={thStyle}>Type</th><th style={thStyle}>Asset</th>
                                <th style={thStyle}>Base</th><th style={thStyle}>Rate</th><th style={thStyle}>€</th><th style={thStyle}>$</th>
                            </tr>
                        </thead>
                        <tbody>
                            {events.items.length === 0 && (
                                <tr><td colSpan={7} style={{ ...tdStyle, color: "#64748b" }}>No entries.</td></tr>
                            )}
                            {events.items.map(ev => {
                                const isSettlement = ev.tax_type === "SETTLEMENT";

                                return (
                                    <tr key={ev.id} data-testid={isSettlement ? "settlement-row" : "ledger-row"}
                                        style={isSettlement ? { backgroundColor: "rgba(0, 200, 83, 0.08)" } : undefined}>
                                        <td style={tdStyle}>{day(ev.created_at)}</td>
                                        <td style={{ ...tdStyle, fontWeight: isSettlement ? "700" : "400", color: isSettlement ? "#00c853" : "#cbd5e1" }}>{ev.tax_type}</td>
                                        <td style={tdStyle}>{ev.symbol ?? "—"}</td>
                                        <td className="mono" style={tdStyle}>{ev.base_usd !== null && ev.base_usd !== undefined ? usd(ev.base_usd) : "—"}</td>
                                        <td className="mono" style={tdStyle}>{ev.rate !== null && ev.rate !== undefined ? `${(Number(ev.rate) * 100).toFixed(2)}%` : "—"}</td>
                                        <td className="mono" style={tdStyle}>{eur(ev.amount_eur)}</td>
                                        <td className="mono" style={tdStyle}>{usd(ev.amount_usd)}</td>
                                    </tr>
                                );
                            })}
                        </tbody>
                    </table>
                </div>
                <div style={{ display: "flex", justifyContent: "space-between", alignItems: "center", marginTop: "12px", fontSize: "13px", color: "#94a3b8" }}>
                    <span>{events.total} entries — page {page} / {pages}</span>
                    <span style={{ display: "flex", gap: "8px" }}>
                        <button style={buttonStyle} disabled={offset === 0} onClick={() => setOffset(Math.max(0, offset - PAGE_SIZE))}>Previous</button>
                        <button style={buttonStyle} disabled={offset + PAGE_SIZE >= (events.total ?? 0)} onClick={() => setOffset(offset + PAGE_SIZE)}>Next</button>
                    </span>
                </div>
            </Section>

            {/* 5. Disposals */}
            <Section title="Disposals">
                <div style={{ overflowX: "auto" }}>
                    <table style={{ width: "100%", borderCollapse: "collapse" }}>
                        <thead>
                            <tr>
                                <th style={thStyle}>Date</th><th style={thStyle}>Asset</th><th style={thStyle}>Qty</th>
                                <th style={thStyle}>Proceeds</th><th style={thStyle}>Cost</th><th style={thStyle}>Gain</th><th style={thStyle}>Taxed</th>
                            </tr>
                        </thead>
                        <tbody>
                            {disposals.length === 0 && (
                                <tr><td colSpan={7} style={{ ...tdStyle, color: "#64748b" }}>No disposals.</td></tr>
                            )}
                            {disposals.map((d, i) => (
                                <tr key={`${d.date}-${d.symbol}-${i}`}>
                                    <td style={tdStyle}>{day(d.date)}</td>
                                    <td style={tdStyle}>{d.symbol}</td>
                                    <td className="mono" style={tdStyle}>{d.qty}</td>
                                    <td className="mono" style={tdStyle}>{eur(d.proceeds_eur)}</td>
                                    <td className="mono" style={tdStyle}>{eur(d.cost_eur)}</td>
                                    <td className="mono" style={{ ...tdStyle, color: d.gain_eur >= 0 ? "#00c853" : "#ff3d00" }}>{eur(d.gain_eur)}</td>
                                    <td style={tdStyle}>{d.taxed ? "yes" : "no"}</td>
                                </tr>
                            ))}
                        </tbody>
                    </table>
                </div>
            </Section>

            {/* 6. Settlement history */}
            <Section title="Settlement history">
                {settlements.length === 0 ? <div style={{ color: "#64748b", fontSize: "13px" }}>No settlement yet.</div> : (
                    <table style={{ width: "100%", borderCollapse: "collapse" }}>
                        <thead>
                            <tr><th style={thStyle}>Date</th><th style={thStyle}>Year</th><th style={thStyle}>€</th><th style={thStyle}>$</th><th style={thStyle}>Rate</th><th style={thStyle}>Source</th></tr>
                        </thead>
                        <tbody>
                            {settlements.map((s, i) => (
                                <tr key={`${s.created_at}-${i}`}>
                                    <td style={tdStyle}>{day(s.created_at)}</td>
                                    <td style={tdStyle}>{s.tax_year}</td>
                                    <td className="mono" style={tdStyle}>{eur(s.amount_eur)}</td>
                                    <td className="mono" style={tdStyle}>{usd(s.amount_usd)}</td>
                                    <td className="mono" style={tdStyle}>{s.usd_per_eur !== null && s.usd_per_eur !== undefined ? Number(s.usd_per_eur).toFixed(4) : "—"}</td>
                                    <td style={tdStyle}>{s.source ?? "—"}</td>
                                </tr>
                            ))}
                        </tbody>
                    </table>
                )}
            </Section>

            {showSettle && (
                <SettleTaxesModal
                    profileId={profileId}
                    taxes={taxes}
                    onClose={() => setShowSettle(false)}
                    onSettled={handleSettled}
                    onRefresh={loadTaxes}
                />
            )}

            {toast && (
                <div role="status" style={{
                    position: "fixed", bottom: "24px", right: "24px", zIndex: 1400, padding: "14px 20px",
                    backgroundColor: "#00c853", color: "#fff", borderRadius: "10px", fontWeight: "600",
                    boxShadow: "0 8px 24px rgba(0,0,0,0.4)"
                }}>
                    {toast}
                </div>
            )}
        </div>
    );
}
