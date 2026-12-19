import React, {useEffect, useRef, useState} from "react";
import {X} from "lucide-react";
import {settleTaxes} from "../api/taxes";

const fmt = (value) =>
    Number(value ?? 0).toLocaleString(undefined, { minimumFractionDigits: 2, maximumFractionDigits: 2 });

// UUID généré à l'ouverture de la modale : un double clic ou un retry réseau ne paie jamais deux fois
export function newRequestId() {
    if (typeof crypto !== "undefined" && typeof crypto.randomUUID === "function") {
        return crypto.randomUUID();
    }

    return "xxxxxxxx-xxxx-4xxx-yxxx-xxxxxxxxxxxx".replace(/[xy]/g, (c) => {
        const r = (Math.random() * 16) | 0;
        const v = c === "x" ? r : (r & 0x3) | 0x8;

        return v.toString(16);
    });
}

// taxes : réponse de GET /taxes ; onSettled(result) est appelé après un paiement réussi ; onRefresh() recharge la page
export default function SettleTaxesModal({ profileId, taxes, onClose, onSettled, onRefresh }) {
    const requestIdRef = useRef(null);
    if (requestIdRef.current === null) requestIdRef.current = newRequestId();

    const [outstanding, setOutstanding] = useState(taxes?.outstanding_eur ?? 0);
    const [partial, setPartial] = useState("");
    const [submitting, setSubmitting] = useState(false);
    const [error, setError] = useState(null);
    const [notice, setNotice] = useState(null);

    useEffect(() => {
        if (taxes?.outstanding_eur !== undefined && taxes?.outstanding_eur !== null) {
            setOutstanding(taxes.outstanding_eur);
        }
    }, [taxes?.outstanding_eur]);

    const rate = taxes?.usd_per_eur_now ?? null;
    const cash = taxes?.cash_usd ?? 0;
    const isCredit = outstanding < 0;
    const partialValue = partial.trim() === "" ? null : Number(partial.replace(",", "."));
    const partialInvalid = partialValue !== null
        && (!Number.isFinite(partialValue) || partialValue <= 0 || partialValue > Math.abs(outstanding));
    const amountEur = partialValue !== null && !partialInvalid ? partialValue : Math.abs(outstanding);
    const amountUsd = rate !== null ? amountEur * rate : null;
    const cashAfter = amountUsd === null ? null : (isCredit ? cash + amountUsd : cash - amountUsd);

    let disabledReason = null;
    if (outstanding === 0) {
        disabledReason = "Nothing to settle.";
    } else if (partialInvalid) {
        disabledReason = `The amount must be between 0.01 and ${fmt(Math.abs(outstanding))} €.`;
    } else if (!isCredit) {
        // can_settle (montant total) ne s'applique que sans montant partiel
        const affordable = partialValue === null
            ? taxes?.can_settle !== false
            : amountUsd === null || cash >= amountUsd;
        if (!affordable) {
            disabledReason = amountUsd !== null
                ? `Insufficient cash: $${fmt(amountUsd)} needed, $${fmt(cash)} available.`
                : "Insufficient cash.";
        }
    }

    const handleConfirm = async () => {
        if (disabledReason || submitting) return;
        setSubmitting(true);
        setError(null);
        setNotice(null);

        try {
            const result = await settleTaxes(profileId, {
                expected_outstanding_eur: outstanding,
                amount_eur: partialValue !== null ? partialValue : null,
                source: "frontend",
                request_id: requestIdRef.current,
            });
            onSettled(result);
        } catch (err) {
            if (err.status === 409) {
                const newAmount = err.detail?.outstanding_eur;
                if (newAmount !== undefined && newAmount !== null) setOutstanding(newAmount);
                setNotice(`The amount changed to €${fmt(newAmount)} because of a new trade. Please check it and confirm again.`);
                if (onRefresh) onRefresh();
            } else {
                setError(err.message || "Payment failed.");
            }
        } finally {
            setSubmitting(false);
        }
    };

    const row = { display: "flex", justifyContent: "space-between", backgroundColor: "#1a233d", padding: "10px 14px", borderRadius: "8px" };

    return (
        <div style={{
            position: "fixed", top: 0, left: 0, width: "100%", height: "100%",
            backgroundColor: "rgba(0, 0, 0, 0.7)", display: "flex", justifyContent: "center", alignItems: "center", zIndex: 1300
        }}>
            <div role="dialog" aria-label="Settle taxes" style={{
                backgroundColor: "#131b2e", border: "1px solid #1e293b", padding: "30px", borderRadius: "16px", width: "420px",
                boxShadow: "0 20px 40px rgba(0, 0, 0, 0.6)"
            }}>
                <div style={{ display: "flex", justifyContent: "space-between", alignItems: "center", marginBottom: "20px" }}>
                    <h3 style={{ margin: 0, fontSize: "18px", color: "#f8fafc" }}>
                        {isCredit ? "Receive tax credit" : "Settle taxes"}
                    </h3>
                    <button onClick={onClose} aria-label="Close" style={{ background: "none", border: "none", color: "#94a3b8", cursor: "pointer" }}>
                        <X size={20} />
                    </button>
                </div>

                {notice && (
                    <div style={{ marginBottom: "14px", padding: "10px 14px", borderRadius: "8px", backgroundColor: "rgba(255, 152, 0, 0.15)", color: "#ff9800", fontSize: "13px" }}>
                        {notice}
                    </div>
                )}

                <div style={{ display: "flex", flexDirection: "column", gap: "10px", marginBottom: "16px", color: "#cbd5e1", fontSize: "14px" }}>
                    <div style={row}>
                        <span style={{ color: "#94a3b8" }}>{isCredit ? "Credit:" : "Amount:"}</span>
                        <span className="mono" style={{ fontWeight: "600" }}>
                            €{fmt(amountEur)}{amountUsd !== null && ` → $${fmt(amountUsd)}`}
                        </span>
                    </div>
                    <div style={row}>
                        <span style={{ color: "#94a3b8" }}>Rate:</span>
                        <span className="mono">{rate !== null ? `1 € = $${Number(rate).toFixed(4)}` : "unknown"}</span>
                    </div>
                    <div style={row}>
                        <span style={{ color: "#94a3b8" }}>Cash:</span>
                        <span className="mono" style={{ fontWeight: "600" }}>
                            ${fmt(cash)}{cashAfter !== null && ` → $${fmt(cashAfter)}`}
                        </span>
                    </div>
                </div>

                <div style={{ marginBottom: "16px" }}>
                    <label htmlFor="settle-partial" style={{ display: "block", fontSize: "13px", color: "#94a3b8", marginBottom: "8px" }}>
                        Partial amount in € (optional, empty = everything)
                    </label>
                    <input
                        id="settle-partial"
                        type="text"
                        inputMode="decimal"
                        placeholder={fmt(Math.abs(outstanding))}
                        value={partial}
                        onChange={(e) => setPartial(e.target.value)}
                        style={{ width: "100%", padding: "12px 14px", boxSizing: "border-box", backgroundColor: "#1a233d", border: "1px solid #2a3a5e", borderRadius: "8px", color: "#f8fafc", fontSize: "14px" }}
                    />
                </div>

                {disabledReason && (
                    <div style={{ marginBottom: "12px", fontSize: "13px", color: "#ff9800" }}>{disabledReason}</div>
                )}
                {error && (
                    <div role="alert" style={{ marginBottom: "12px", fontSize: "13px", color: "#ff3d00" }}>{error}</div>
                )}

                <div style={{ display: "flex", gap: "12px" }}>
                    <button
                        onClick={handleConfirm}
                        disabled={Boolean(disabledReason) || submitting}
                        style={{
                            flex: 1, padding: "12px", backgroundColor: disabledReason ? "#2a3a5e" : "#00c853", color: "#fff",
                            border: "none", borderRadius: "8px", fontWeight: "600",
                            cursor: disabledReason || submitting ? "not-allowed" : "pointer"
                        }}
                    >
                        {submitting ? "Processing..." : (isCredit ? "Confirm credit" : "Confirm payment")}
                    </button>
                    <button
                        onClick={onClose}
                        style={{ flex: 1, padding: "12px", backgroundColor: "#1a233d", color: "#94a3b8", border: "1px solid #2a3a5e", borderRadius: "8px", fontWeight: "600", cursor: "pointer" }}
                    >
                        Cancel
                    </button>
                </div>
            </div>
        </div>
    );
}
