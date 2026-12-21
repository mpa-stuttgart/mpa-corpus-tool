import { describe, expect, it } from "vitest"
import { levelHint, levelName, moveTo, problems, sameLevels, validAspectName,
         type EditableLevel } from "./levels"

const level = (id: string, name_de = "Name", name_en = ""): EditableLevel =>
    ({ id, name_de, name_en, hint_de: "", hint_en: "" })

describe("levelName", () => {
    it("speaks the interface's language and falls back to the other, then the id", () => {
        const both = { id: "full", name_de: "Vollständig", name_en: "Full" }
        expect(levelName(both, "de")).toBe("Vollständig")
        expect(levelName(both, "en-US")).toBe("Full")
        expect(levelName({ id: "full", name_de: "Vollständig", name_en: "" }, "en-US"))
            .toBe("Vollständig")
        expect(levelName({ id: "full" }, "de")).toBe("full")
    })

    it("does the same for the description", () => {
        expect(levelHint({ hint_de: "", hint_en: "Only text." }, "de")).toBe("Only text.")
        expect(levelHint({}, "de")).toBe("")
    })
})

describe("moveTo", () => {
    it("puts one entry down where it was dropped", () => {
        expect(moveTo(["a", "b", "c"], 0, 2)).toEqual(["b", "c", "a"])
        expect(moveTo(["a", "b", "c"], 2, 0)).toEqual(["c", "a", "b"])
        expect(moveTo(["a", "b", "c"], 1, 1)).toEqual(["a", "b", "c"])
    })

    it("refuses to leave the list", () => {
        expect(moveTo(["a", "b", "c"], 2, 3)).toEqual(["a", "b", "c"])
        expect(moveTo(["a", "b", "c"], -1, 0)).toEqual(["a", "b", "c"])
    })
})

describe("validAspectName", () => {
    it("takes what the seed and plugins write", () => {
        for (const name of ["minimal", "semantic-search", "pdf/figures", "vlm_text"])
            expect(validAspectName(name)).toBe(true)
    })

    it("refuses the picker's own choices and what would need quoting", () => {
        for (const name of ["", "*", "none", "custom", "mit leerzeichen", "a,b"])
            expect(validAspectName(name)).toBe(false)
    })
})

describe("sameLevels", () => {
    it("ignores what the server adds and surrounding blanks", () => {
        expect(sameLevels(
            [{ ...level("a"), served: false }],
            [{ ...level("a"), name_de: " Name " }],
        )).toBe(true)
        expect(sameLevels([level("a"), level("b")], [level("b"), level("a")])).toBe(false)
    })
})

describe("problems", () => {
    it("names what the server would refuse", () => {
        expect(problems([level("a b")])).toEqual([{ index: 0, key: "badName" }])
        expect(problems([level("a"), level("a")])).toEqual([{ index: 1, key: "twice" }])
        expect(problems([level("minimal", "", "")])).toEqual([])
    })
})
