import { describe, expect, it } from "vitest";
import {
    COLUMNS_SAVE_ID_PREFIX,
    COLUMNS_STORAGE_PREFIX,
    SESSION_KEYS,
    STORAGE_KEYS,
} from "./storageKeys";

describe("the storage names (the tool is called MPA)", () => {
    it("all carry the mpa- prefix", () => {
        for (const name of [...Object.values(STORAGE_KEYS), ...Object.values(SESSION_KEYS),
                            COLUMNS_SAVE_ID_PREFIX]) {
            expect(name.startsWith("mpa-")).toBe(true);
        }
        expect(COLUMNS_STORAGE_PREFIX).toBe("reka:mpa-columns:");
    });
});
