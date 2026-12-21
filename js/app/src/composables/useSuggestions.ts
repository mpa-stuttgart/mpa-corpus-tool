import { computed, ref } from "vue";
import { useI18n } from "vue-i18n";

/** Size of the starter-suggestion pool in the locale catalogs
 *  (`agent.suggestion1` … `agent.suggestion{N}`). */
const POOL_SIZE = 12;

/** How many suggestions a view shows at once. */
const SHOWN = 3;

/**
 * Three starter suggestions, drawn at random from the pool so the empty state
 * does not greet every visit with the same three lines.
 *
 * The draw is deliberately NOT on a timer: rows that swap themselves while
 * someone reads them are a moving target, and one of them is about to be
 * clicked. It happens on setup and again whenever the caller says the empty
 * state is being entered afresh ({@link reshuffle} — a restart or a new chat),
 * which is the moment a second sample is worth anything.
 *
 * Texts resolve through the locale, so a language switch keeps the drawn set
 * and swaps the wording.
 */
export function useSuggestions() {
    const { t } = useI18n();
    const drawn = ref(draw());
    const suggestions = computed(() =>
        drawn.value.map((n) => t(`agent.suggestion${n}`)),
    );
    function reshuffle() {
        drawn.value = draw();
    }
    return { suggestions, reshuffle };
}

/** Fisher-Yates over the pool indices, first {@link SHOWN} taken. */
function draw(): number[] {
    const pool = Array.from({ length: POOL_SIZE }, (_, i) => i + 1);
    for (let i = pool.length - 1; i > 0; i--) {
        const j = Math.floor(Math.random() * (i + 1));
        [pool[i], pool[j]] = [pool[j], pool[i]];
    }
    return pool.slice(0, SHOWN);
}
