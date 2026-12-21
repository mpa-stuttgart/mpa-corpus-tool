<script setup lang="ts">
import { computed } from "vue";
import { useI18n } from "vue-i18n";
import { AlertTriangle, Info, XCircle } from "@lucide/vue";
import { diagnosticText, interpretWithCount } from "@/lib/query/interpret";
import type { Registry } from "@/lib/query/registry";
import type { Ast, Diagnostic } from "@/lib/query/types";

/**
 * The interpretation line and the inline diagnostics (docs/develop/query-language.md §7.6).
 *
 * Always visible while the query is non-empty, generated from the AST rather
 * than from the source string, and non-blocking: a warning explains, it never
 * takes the results away. Each diagnostic that carries a suggestion offers it as
 * a clickable fix, which rewrites the span it points at.
 */
const props = defineProps<{
    ast: Ast;
    /** The current query string — a suggestion patches this by span. */
    source: string;
    registry: Registry;
    /** Result count for the line; null while unknown (first load, error). */
    count: number | null;
}>();

const emit = defineEmits<{ "apply-fix": [value: string] }>();

const { t } = useI18n();

const sentence = computed(() =>
    interpretWithCount(props.ast.root, props.count, {
        registry: props.registry,
        translate: (key, params) => t(key, params ?? {}),
    }),
);

const diagnostics = computed(() => props.ast.diagnostics);

function message(diagnostic: Diagnostic): string {
    return diagnosticText(diagnostic, (key, params) => t(key, params ?? {}));
}

function icon(diagnostic: Diagnostic) {
    if (diagnostic.severity === "error") return XCircle;
    return diagnostic.severity === "warning" ? AlertTriangle : Info;
}

function tone(diagnostic: Diagnostic): string {
    if (diagnostic.severity === "error") return "text-destructive";
    return diagnostic.severity === "warning" ? "text-amber-600 dark:text-amber-500" : "text-muted-foreground";
}

/** Apply a "did you mean": replace the diagnostic's span in the query string. */
function applyFix(diagnostic: Diagnostic) {
    if (!diagnostic.suggestion) return;
    const [from, to] = diagnostic.span;
    const next =
        props.source.slice(0, from) + diagnostic.suggestion.replacement + props.source.slice(to);
    emit("apply-fix", next);
}
</script>

<template>
    <div v-if="sentence || diagnostics.length" class="space-y-0.5 text-xs">
        <p v-if="sentence" class="text-muted-foreground">{{ sentence }}</p>
        <p
            v-for="(diagnostic, index) in diagnostics"
            :key="index"
            class="flex items-start gap-1.5"
            :class="tone(diagnostic)"
        >
            <component :is="icon(diagnostic)" class="mt-0.5 size-3 shrink-0" />
            <span class="min-w-0 flex-1">
                {{ message(diagnostic) }}
                <button
                    v-if="diagnostic.suggestion"
                    type="button"
                    class="ml-1 underline underline-offset-2 hover:no-underline"
                    @click="applyFix(diagnostic)"
                >
                    {{ t("query.diag.applyFix", { value: diagnostic.suggestion.label }) }}
                </button>
            </span>
        </p>
    </div>
</template>
