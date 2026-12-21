/**
 * The installation's model offer (`backend.data.model_offer`, 2026-12-16):
 * per slot a list of model names, or no entry for every model that qualifies.
 * Pure helpers for `ModelOffer.vue`; the server holds the setting.
 */

export const SLOTS = ["chat", "vision", "embedding"] as const;
export type Slot = (typeof SLOTS)[number];

/** A slot left out offers every model that qualifies for it. */
export type Offer = Partial<Record<Slot, string[]>>;

export interface OfferModel {
    name: string;
    size_gb: number;
    note?: string | null;
}

export interface OfferPage {
    offer: Offer;
    catalog: Record<Slot, OfferModel[]>;
    source: "live" | "cache" | "asleep";
}

/** One row of a slot: a model of the catalogue, or a chosen name the
 *  catalogue does not hold right now (store asleep, model removed). */
export interface Candidate extends OfferModel {
    missing: boolean;
}

export function isOffered(offer: Offer, slot: Slot, name: string): boolean {
    const chosen = offer[slot];
    return !chosen || chosen.includes(name);
}

/** The catalogue's models of a slot, then the chosen names it lacks: a
 *  name is never dropped from the list just because the store sleeps. */
export function candidates(page: OfferPage, slot: Slot): Candidate[] {
    const listed = (page.catalog[slot] ?? []).map((m) => ({ ...m, missing: false }));
    const known = new Set(listed.map((m) => m.name));
    const gone = (page.offer[slot] ?? []).filter((n) => !known.has(n))
        .map((name) => ({ name, size_gb: 0, missing: true }));
    return [...listed, ...gone];
}

/**
 * The offer with one model of a slot switched. The first switch in a slot
 * that offers everything turns it into a list of what it offers now, minus
 * that one: from then on a model new to the store is not offered until it
 * is chosen. "Offer all" gives the list up again ({@link offerAll}).
 */
export function toggle(offer: Offer, slot: Slot, name: string, all: readonly string[]): Offer {
    const current = offer[slot] ?? [...all];
    const next = current.includes(name) ? current.filter((n) => n !== name) : [...current, name];
    return { ...offer, [slot]: next };
}

export function offerAll(offer: Offer, slot: Slot): Offer {
    const next = { ...offer };
    delete next[slot];
    return next;
}
