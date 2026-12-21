import { describe, expect, it } from "vitest";
import { DOC_DRAG_MIME } from "./dragDoc";
import { hasQuoteDragData, readQuoteDragData, setQuoteDragData } from "./dragQuote";
import type { Quote } from "./quotes";

/**
 * What a dragged passage carries.
 *
 * The gesture existed before this module did — a selection drags without anyone
 * asking for it — and it carried `text/plain` and nothing else: the wording
 * arrived in the composer, the report and the page it came from did not. An
 * answer built on such a passage cannot cite it, which is the one thing this
 * tool promises. So every test here is about the ORIGIN surviving the drag.
 */

/** The bit of `DataTransfer` a drag actually uses, as a double: the suite runs
 *  without a DOM, and the real one cannot be constructed outside a drag. */
function transfer(): DragEvent {
    const data = new Map<string, string>();
    return {
        dataTransfer: {
            get types() { return [...data.keys()]; },
            setData(type: string, value: string) { data.set(type, value); },
            getData(type: string) { return data.get(type) ?? ""; },
            effectAllowed: "none",
        },
    } as unknown as DragEvent;
}

const PASSAGE: Quote = {
    kind: "viewer",
    label: "1998-0421.pdf, S. 12",
    file: "1998-0421.pdf",
    place: "S. 12",
    address: { file_id: 7, file_version: 2, item_type: "mpa/page", item_id: 91,
               locator: { page_no: 12 } },
    text: "Die Zugfestigkeit betrug 480 MPa.",
};

describe("a passage crossing a drag", () => {
    it("arrives with the place it came from, not just the wording", () => {
        const event = transfer();

        setQuoteDragData(event, PASSAGE);

        const read = readQuoteDragData(event);
        expect(read?.text).toBe(PASSAGE.text);
        expect(read?.file).toBe("1998-0421.pdf");
        expect(read?.place).toBe("S. 12");
        // The address is what lets the chip open the passage again — reduced to
        // a filename it would point at page `undefined` of a report.
        expect(read?.address).toMatchObject({ item_type: "mpa/page", item_id: 91 });
    });

    it("says where it is from to the world outside too", () => {
        // A drop into a mail or an editor gets `text/plain`, which the browser
        // fills with the bare selection. Overwritten with the quote block, so
        // the passage travels with its source line wherever it lands.
        const event = transfer();

        setQuoteDragData(event, PASSAGE);

        const plain = event.dataTransfer!.getData("text/plain");
        expect(plain).toContain("1998-0421.pdf, S. 12");
        expect(plain).toContain("Die Zugfestigkeit betrug 480 MPa.");
    });

    it("is inert to a drag that carries something else", () => {
        // A composer takes reports, passages and desktop files, and must stay
        // still for everything else — a link, a picture from another tab.
        const event = transfer();
        event.dataTransfer!.setData(DOC_DRAG_MIME, JSON.stringify({ file: "a.pdf" }));
        event.dataTransfer!.setData("text/plain", "irgendein Text");

        expect(hasQuoteDragData(event)).toBe(false);
        expect(readQuoteDragData(event)).toBeNull();
    });

    it("refuses a passage with no wording", () => {
        // Nothing to quote: a chip holding an empty selection would say a
        // report page was quoted and show nothing of it.
        const event = transfer();
        event.dataTransfer!.setData(
            "application/x-mpa-quote",
            JSON.stringify({ ...PASSAGE, text: "   " }));

        expect(readQuoteDragData(event)).toBeNull();
    });

    it("survives a payload that is not ours at all", () => {
        const event = transfer();
        event.dataTransfer!.setData("application/x-mpa-quote", "{ kaputt");

        expect(readQuoteDragData(event)).toBeNull();
    });
});
