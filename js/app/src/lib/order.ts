/**
 * Sort orders for the sources browser.
 *
 * A sort key is one of two things, and until 2026-08-29 the difference was not
 * drawn: `name` and `length` are properties the HOST has of every file — what
 * a report is called, how many parts it fell into — while `date` and `type`
 * were two of the MPA's own facts, `year` and `doc_type`, under names of their
 * own. A department indexing contracts got a "Datum" sorting by a year nothing
 * states, and no way to sort by its own revision.
 *
 * So the list is not a constant here any more: `GET /api/filters` publishes it
 * (`orders`, `default_order`), because half of it is a property of the adopted
 * data set — one entry per sortable declared field. The three host keys are
 * labelled from `sources.sort.*`; a field is labelled by what it is CALLED,
 * which is the name its declaration gives and the word on its badge.
 *
 * "relevance" is the BM25 score and only exists while a keyword query is
 * present; a pure listing has none, so the composable maps it to the state's
 * default when listing (see usePdfList).
 */

/** The score. Not in the published list — it is not a fact about a file. */
export const RELEVANCE: OrderKey = "relevance";

/** What marks an order that names a field (`shared.FIELD_ORDER`). */
export const FIELD_ORDER = "field:";

/** An order key is opaque to the client: one of the host's, or `field:<id>`. */
export type OrderKey = string;

/** One sort key as `/api/filters` publishes it. */
export interface SortOrder {
    key: OrderKey;
    /** Name per locale for a field order; empty for a host order, which is
     *  named by the interface catalogue. */
    name: Record<string, string>;
}

/** The field id an order names, or "" for one of the host's own
 *  (`shared.field_order`). */
export function fieldOf(order: OrderKey): string {
    return order.startsWith(FIELD_ORDER) ? order.slice(FIELD_ORDER.length) : "";
}

/** The orders offered, given what the data set published. Relevance is offered
 *  only while a keyword query is present — there is no score without one. */
export function offeredOrders(
    orders: readonly SortOrder[],
    searching: boolean,
): SortOrder[] {
    const list = orders.map((o) => ({ ...o }));
    return searching ? [{ key: RELEVANCE, name: {} }, ...list] : list;
}

/** Effective order actually sent to the API, given whether a query is present
 *  and what this data set falls back to. */
export function effectiveOrder(
    order: OrderKey,
    hasQuery: boolean,
    fallback: OrderKey,
): OrderKey {
    return !hasQuery && order === RELEVANCE ? fallback : order;
}

/**
 * Is this order one the current data set can answer.
 *
 * A saved link and a stored search outlive the graph that was adopted when
 * they were made, so an order can name a field nobody declares any more. The
 * server falls back rather than refusing; the picker has to show something,
 * and showing a key it cannot label would be a blank row.
 */
export function knownOrder(
    order: OrderKey,
    orders: readonly SortOrder[],
    searching: boolean,
): boolean {
    return offeredOrders(orders, searching).some((o) => o.key === order);
}
