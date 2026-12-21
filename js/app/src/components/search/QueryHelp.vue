<script setup lang="ts">
import { computed } from "vue";
import { useI18n } from "vue-i18n";
import {
    Dialog,
    DialogContent,
    DialogDescription,
    DialogHeader,
    DialogTitle,
} from "@/components/ui/dialog";
import { ScrollArea } from "@/components/ui/scroll-area";
import { fieldName, getField, labelOf, operatorWords, type Registry } from "@/lib/query/registry";

/**
 * The cheat sheet behind the "?" of the field (docs/develop/query-language.md §7.7): the operator
 * table, the match modes and the available fields WITH their types — generated
 * from the registry, so it cannot drift away from what the parser accepts.
 */
const props = defineProps<{ open: boolean; registry: Registry }>();
const emit = defineEmits<{ "update:open": [value: boolean] }>();

const { t, locale } = useI18n();

/** Field heads and keywords are spelled in the UI language — like the field. */
const lang = computed(() => String(locale.value));
const name = (key: string) => {
    const field = getField(props.registry, key);
    return field ? fieldName(field, lang.value) : key;
};

const open = computed({
    get: () => props.open,
    set: (value: boolean) => emit("update:open", value),
});

/** Operators, spelled with real fields of this corpus and in the UI language. */
const OPERATORS = computed(() => {
    const or = operatorWords(lang.value).or;
    return [
        { syntax: `${name("doc_type")}:Bericht`, key: "eq" },
        { syntax: `${name("doc_type")}:Bericht,Gutachten`, key: "multi" },
        { syntax: `-${name("doc_type")}:Bericht`, key: "negate" },
        { syntax: `${name("year")}:>2000`, key: "gt" },
        { syntax: `${name("year")}:2000..2010`, key: "range" },
        { syntax: `${name("standard")}:*`, key: "exists" },
        { syntax: `${name("customer")}:"Muster GmbH"`, key: "quoted" },
        { syntax: `a ${or} b`, key: "or" },
        { syntax: `(a ${or} b) c`, key: "group" },
    ];
});

const MODES = ["analyzed", "phrase", "exact", "wildcard", "fuzzy", "regex"] as const;

const MODE_SYNTAX: Record<(typeof MODES)[number], string> = {
    analyzed: "rechnung",
    phrase: "\"offene rechnung\"",
    exact: "=\"Rechnung\"",
    wildcard: "rechn*",
    fuzzy: "rechnung~",
    regex: "/1\\.4\\d{3}/",
};

/** Where a term is looked for — the scopes, spelled out (§ text scopes). */
const SCOPES = computed(() => [
    { syntax: `${name("title")}:zugversuch`, key: "title" },
    { syntax: `${name("content")}:zugversuch`, key: "content" },
    { syntax: `${name("title")}:/MPA[- ]?\\d+/`, key: "regex" },
]);

/** The filter fields — the scope heads are terms, not filters, and listed above. */
const fields = computed(() => props.registry.filter((field) => !field.textScope));
</script>

<template>
    <Dialog v-model:open="open">
        <DialogContent class="max-w-2xl">
            <DialogHeader>
                <DialogTitle>{{ t("query.help.title") }}</DialogTitle>
                <DialogDescription>{{ t("query.help.intro") }}</DialogDescription>
            </DialogHeader>

            <ScrollArea class="max-h-[60vh]">
                <div class="space-y-5 pr-3">
                    <section>
                        <h3 class="mb-1.5 text-sm font-semibold">{{ t("query.help.operators") }}</h3>
                        <dl class="space-y-1 text-sm">
                            <div v-for="entry in OPERATORS" :key="entry.syntax" class="flex gap-3">
                                <dt class="w-52 shrink-0 font-mono text-xs">{{ entry.syntax }}</dt>
                                <dd class="text-muted-foreground">
                                    {{ t(`query.help.op.${entry.key}`) }}
                                </dd>
                            </div>
                        </dl>
                    </section>

                    <section>
                        <h3 class="mb-1.5 text-sm font-semibold">{{ t("query.help.modes") }}</h3>
                        <dl class="space-y-1 text-sm">
                            <div v-for="mode in MODES" :key="mode" class="flex gap-3">
                                <dt class="w-52 shrink-0 font-mono text-xs">
                                    {{ MODE_SYNTAX[mode] }}
                                </dt>
                                <dd class="text-muted-foreground">
                                    {{ t(`query.mode.${mode}.help`) }}
                                </dd>
                            </div>
                        </dl>
                    </section>

                    <section>
                        <h3 class="mb-1.5 text-sm font-semibold">{{ t("query.help.scopes") }}</h3>
                        <dl class="space-y-1 text-sm">
                            <div v-for="entry in SCOPES" :key="entry.syntax" class="flex gap-3">
                                <dt class="w-52 shrink-0 font-mono text-xs">{{ entry.syntax }}</dt>
                                <dd class="text-muted-foreground">
                                    {{ t(`query.help.scope.${entry.key}`) }}
                                </dd>
                            </div>
                        </dl>
                    </section>

                    <section>
                        <h3 class="mb-1.5 text-sm font-semibold">{{ t("query.help.fields") }}</h3>
                        <dl class="space-y-1 text-sm">
                            <div v-for="field in fields" :key="field.key" class="flex gap-3">
                                <dt class="w-52 shrink-0 font-mono text-xs">
                                    {{ fieldName(field, lang) }}:
                                </dt>
                                <dd class="text-muted-foreground">
                                    {{ labelOf(field, t, lang) }}
                                    <span class="opacity-70">
                                        · {{ t(`query.type.${field.type}`) }}
                                        <template v-if="field.multi">
                                            · {{ t("query.help.multi") }}
                                        </template>
                                    </span>
                                </dd>
                            </div>
                        </dl>
                    </section>
                </div>
            </ScrollArea>
        </DialogContent>
    </Dialog>
</template>
