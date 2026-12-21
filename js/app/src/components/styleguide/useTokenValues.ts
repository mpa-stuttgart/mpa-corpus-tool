import { nextTick, onMounted, ref, watch } from "vue";
import { useSettingsStore } from "@/stores/settings";

/**
 * The computed value of a set of custom properties, re-read after every theme
 * flip.
 *
 * The styleguide reads the tokens out of the live document rather than
 * repeating their values in TypeScript. A page that restates what `index.css`
 * says is a second source of truth, and the moment the two disagree the wrong
 * one is the one being read.
 *
 * Re-read on `nextTick`, not synchronously: the `dark` class is applied by a
 * pre-flush watcher in the settings store, so at the moment the theme ref
 * changes the document still carries the old palette.
 */
export function useTokenValues(names: () => string[]) {
    const settings = useSettingsStore();
    const values = ref<Record<string, string>>({});

    function read() {
        const style = getComputedStyle(document.documentElement);
        values.value = Object.fromEntries(
            names().map((name) => [name, style.getPropertyValue(name).trim()]),
        );
    }

    onMounted(read);
    watch(() => settings.theme, () => void nextTick(read));

    return values;
}

/**
 * An oklch value as the sRGB hex a report, a Word document or a mail signature
 * can use. Documents outside this app are supposed to carry the same colours
 * (see the house rules), and nothing outside a browser understands oklch.
 *
 * The conversion runs through the bitmap, not through `fillStyle`: Chromium
 * serialises a CSS Color 4 value back as itself — asking for `oklch(1 0 0)`
 * returns `oklch(1 0 0)`, not `#ffffff` — so only painting the pixel and
 * reading it back actually converts anything.
 *
 * A value with alpha keeps it in the output rather than being flattened
 * against a guessed background: `--border` in dark mode is white at 10 %, and
 * "#FFFFFF" alone would be a lie about it.
 */
const REJECTED = "#010203";
let probe: CanvasRenderingContext2D | null | undefined;

export function toSrgb(value: string): string {
    if (!value) return "";
    if (probe === undefined) {
        const canvas = document.createElement("canvas");
        canvas.width = 1;
        canvas.height = 1;
        probe = canvas.getContext("2d", { willReadFrequently: true });
    }
    if (!probe) return "";

    // An unparseable value leaves the previous fillStyle standing, so seed one
    // no token will legitimately equal and read "unchanged" as "not a colour".
    probe.fillStyle = REJECTED;
    probe.fillStyle = value;
    if (probe.fillStyle === REJECTED) return "";

    probe.clearRect(0, 0, 1, 1);
    probe.fillRect(0, 0, 1, 1);
    const [r, g, b, a] = probe.getImageData(0, 0, 1, 1).data;
    if (a === 0) return "";

    const hex = `#${[r, g, b].map((c) => c.toString(16).padStart(2, "0")).join("")}`.toUpperCase();
    return a === 255 ? hex : `${hex} · ${Math.round((a / 255) * 100)} %`;
}
