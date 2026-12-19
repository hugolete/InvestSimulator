/**
 * Tests Frontend - Taxes (TaxesPage, SettleTaxesModal)
 */

jest.mock("../api/api", () => ({
    apiGet: jest.fn(),
    apiPost: jest.fn(),
    apiDelete: jest.fn(),
    apiPut: jest.fn(),
    apiForm: jest.fn(),
}));

jest.mock("../api/taxes", () => ({
    getTaxes: jest.fn(),
    getTaxEvents: jest.fn(),
    getTaxDisposals: jest.fn(),
    settleTaxes: jest.fn(),
    setTaxRegime: jest.fn(),
}));

import React from "react";
import { render, screen, fireEvent, waitFor } from "@testing-library/react";
import { MemoryRouter, Routes, Route, Outlet } from "react-router-dom";
import * as taxesApi from "../api/taxes";
import TaxesPage from "../pages/TaxesPage";
import SettleTaxesModal from "../components/SettleTaxesModal";

const baseTaxes = {
    tax_regime: "BE",
    usd_per_eur_now: 1.2,
    cash_usd: 1000,
    can_settle: true,
    booked_eur: 100,
    settled_eur: 40,
    outstanding_eur: 60,
    outstanding_usd: 72,
    by_type: { TOB: 100 },
    by_year: [{ year: 2026, booked_eur: 100, settled_eur: 40, outstanding_eur: 60 }],
    by_asset: [{ asset_id: 1, symbol: "NVDA", booked_eur: 80 }],
    years: [],
    settlements: [],
};

const renderPage = (refreshProfile = jest.fn()) =>
    render(
        <MemoryRouter initialEntries={["/dashboard/taxes"]}>
            <Routes>
                <Route path="/dashboard" element={<Outlet context={{ refreshProfile, openProfileSettings: jest.fn() }} />}>
                    <Route path="taxes" element={<TaxesPage profileId={1} />} />
                </Route>
            </Routes>
        </MemoryRouter>
    );

beforeEach(() => {
    jest.clearAllMocks();
    taxesApi.getTaxes.mockResolvedValue(baseTaxes);
    taxesApi.getTaxEvents.mockResolvedValue({ total: 0, items: [] });
    taxesApi.getTaxDisposals.mockResolvedValue({ items: [] });
});

describe("TaxesPage", () => {
    test("gère une liste 'years' vide", async () => {
        renderPage();
        expect(await screen.findByText("No capital gains data yet.")).toBeInTheDocument();
        expect(screen.getByRole("button", { name: "Settle" })).toBeInTheDocument();
    });

    test("crédit : 'in your favour' et bouton 'Receive credit'", async () => {
        taxesApi.getTaxes.mockResolvedValue({ ...baseTaxes, outstanding_eur: -5, outstanding_usd: -6 });
        renderPage();
        expect(await screen.findByText(/in your favour/)).toBeInTheDocument();
        expect(screen.getByRole("button", { name: "Receive credit" })).toBeInTheDocument();
    });

    test("taxes désactivées sans solde : notice grise", async () => {
        taxesApi.getTaxes.mockResolvedValue({ ...baseTaxes, tax_regime: null, outstanding_eur: 0, outstanding_usd: 0 });
        renderPage();
        expect(await screen.findByText(/turned off for this profile/)).toBeInTheDocument();
        expect(screen.queryByRole("button", { name: "Settle" })).not.toBeInTheDocument();
    });

    test("met en évidence les lignes SETTLEMENT du registre", async () => {
        taxesApi.getTaxEvents.mockResolvedValue({
            total: 2,
            items: [
                { id: 2, created_at: "2026-03-01T10:00:00", tax_type: "SETTLEMENT", amount_eur: -40, amount_usd: -48 },
                { id: 1, created_at: "2026-02-01T10:00:00", tax_type: "TOB", symbol: "NVDA", amount_eur: 1, amount_usd: 1.2 },
            ],
        });
        renderPage();
        await screen.findAllByTestId("ledger-row");
        expect(screen.getAllByTestId("settlement-row")).toHaveLength(1);
    });
});

describe("SettleTaxesModal", () => {
    const renderModal = (taxes = baseTaxes, props = {}) =>
        render(<SettleTaxesModal profileId={1} taxes={taxes} onClose={jest.fn()} onSettled={jest.fn()} onRefresh={jest.fn()} {...props} />);

    test("envoie expected_outstanding_eur, source frontend et un request_id", async () => {
        const onSettled = jest.fn();
        taxesApi.settleTaxes.mockResolvedValue({ direction: "pay", amount_eur: 60, amount_usd: 72 });
        renderModal(baseTaxes, { onSettled });

        fireEvent.click(screen.getByRole("button", { name: "Confirm payment" }));

        await waitFor(() => expect(onSettled).toHaveBeenCalled());
        const [profileId, body] = taxesApi.settleTaxes.mock.calls[0];
        expect(profileId).toBe(1);
        expect(body).toMatchObject({ expected_outstanding_eur: 60, amount_eur: null, source: "frontend" });
        expect(typeof body.request_id).toBe("string");
        expect(body.request_id.length).toBeGreaterThan(8);
    });

    test("bouton désactivé avec la raison si le cash est insuffisant", () => {
        renderModal({ ...baseTaxes, can_settle: false, cash_usd: 10 });
        expect(screen.getByRole("button", { name: "Confirm payment" })).toBeDisabled();
        expect(screen.getByText(/Insufficient cash/)).toBeInTheDocument();
    });

    test("409 : affiche le nouveau montant et redemande confirmation", async () => {
        const onRefresh = jest.fn();
        const err = Object.assign(new Error("changed"), { status: 409, detail: { message: "changed", outstanding_eur: 70 } });
        taxesApi.settleTaxes.mockRejectedValueOnce(err);
        renderModal(baseTaxes, { onRefresh });

        fireEvent.click(screen.getByRole("button", { name: "Confirm payment" }));

        expect(await screen.findByText(/amount changed to €70\.00 because of a new trade/)).toBeInTheDocument();
        expect(onRefresh).toHaveBeenCalled();

        taxesApi.settleTaxes.mockResolvedValueOnce({ direction: "pay", amount_eur: 70, amount_usd: 84 });
        fireEvent.click(screen.getByRole("button", { name: "Confirm payment" }));
        await waitFor(() => expect(taxesApi.settleTaxes).toHaveBeenCalledTimes(2));
        expect(taxesApi.settleTaxes.mock.calls[1][1].expected_outstanding_eur).toBe(70);
    });

    test("400 : affiche le message du serveur", async () => {
        taxesApi.settleTaxes.mockRejectedValueOnce(Object.assign(new Error("nothing owed"), { status: 400 }));
        renderModal();
        fireEvent.click(screen.getByRole("button", { name: "Confirm payment" }));
        expect(await screen.findByRole("alert")).toHaveTextContent("nothing owed");
    });
});
