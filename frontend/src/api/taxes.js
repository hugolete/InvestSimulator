// taxes.js
import { apiGet, apiPost, apiPut } from "./api"

function buildQuery(params) {
    const query = new URLSearchParams()
    Object.entries(params).forEach(([key, value]) => {
        if (value !== undefined && value !== null && value !== "") query.append(key, value)
    })
    const str = query.toString()

    return str ? `?${str}` : ""
}

export async function getTaxes(profileId, year) {
    return apiGet(`/api/profiles/${profileId}/taxes${buildQuery({ year })}`)
}

export async function getTaxEvents(profileId, { year, type, asset, limit = 50, offset = 0 } = {}) {
    return apiGet(`/api/profiles/${profileId}/taxes/events${buildQuery({ year, type, asset, limit, offset })}`)
}

export async function getTaxDisposals(profileId, year) {
    return apiGet(`/api/profiles/${profileId}/taxes/disposals${buildQuery({ year })}`)
}

// body : {expected_outstanding_eur, amount_eur, source, request_id}
export async function settleTaxes(profileId, body) {
    return apiPost(`/api/profiles/${profileId}/taxes/settle`, body)
}

// regime : "BE" ou null
export async function setTaxRegime(profileId, regime) {
    return apiPut(`/api/profiles/${profileId}/tax`, { tax_regime: regime })
}
