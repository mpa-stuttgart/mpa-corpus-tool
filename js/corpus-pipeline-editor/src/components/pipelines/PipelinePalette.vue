<script setup lang="ts">
import { computed } from "vue";
import { useI18n } from "vue-i18n";
import { CircleQuestionMark } from "@lucide/vue";
import { Button } from "../../ui/button";
import { Popover, PopoverContent, PopoverTrigger } from "../../ui/popover";
import { ScrollArea } from "../../ui/scroll-area";
import { TooltipHint } from "../../ui/tooltip";
import { usePipelineStore } from "../../stores/pipelines";
import { contentTypeName } from "../../lib/contentTypes";
import { useNodeLabel } from "../../lib/useNodeLabel";
import EditorHelp from "./EditorHelp.vue";
import { paletteSections } from "./palette";

const emit = defineEmits<{ add: [kind: string] }>();

const { t, te, locale } = useI18n();
const store = usePipelineStore();
const { kindLabel, kindDescription } = useNodeLabel();

/**
 * The palette, in blocks — and a plugin's steps are a block of their OWN.
 *
 * Grouping everything by `group` alone put `pdf:extract` under "Erschliessung"
 * between two steps of the engine, `pdf:figures` under "Erkennung" and
 * `pdf:transcribe` under "Modelle": what one plugin brings was scattered over
 * five cards, and which of them would still be there with that plugin switched
 * off was not readable anywhere. The engine's own kinds keep their groups —
 * those say what a step DOES, which is the useful question among steps that are
 * all always available.
 */
const sections = computed(() => paletteSections(store.nodeTypes, locale.value));

function groupLabel(group: string): string {
    const key = `pipeline.group.${group}`;
    return te(key) ? t(key) : group;
}
</script>

<!-- Palette. One bordered card per group with its own header and divided
     rows — the house reference shape. Sticky headers were the wrong tool: they
     painted over the scrollbar and still left it unclear where a group ended. -->
<template>
    <aside data-tour="editor.palette" class="flex w-60 shrink-0 flex-col border-r bg-background">
        <header class="flex shrink-0 items-center gap-2 border-b px-3 py-2">
            <h2 class="text-sm font-semibold">{{ t("pipeline.palette") }}</h2>
            <!-- How the editor works, read once. It stood as a
                 permanent paragraph under the list, and only the two
                 routing gestures were in it — so the one thing a
                 reader of this canvas cannot guess, which line brings
                 a step its items and which merely grounds it, was
                 drawn and never said. -->
            <!-- Click, not hover — every ? on these pages opens on
                 click now; hover-only reads as broken beside them. -->
            <Popover>
                <PopoverTrigger as-child>
                    <Button
                        size="icon-sm"
                        variant="ghost"
                        data-tour="editor.help"
                        class="-my-1 ml-auto size-6"
                        :aria-label="t('pipeline.helpLabel')"
                    >
                        <CircleQuestionMark class="size-3.5" />
                    </Button>
                </PopoverTrigger>
                <!-- Drawn, not described: the one rule of this canvas
                     that cannot be guessed — which line brings a step
                     its items and which merely grounds it — is a
                     picture, so it is shown as one. See EditorHelp. -->
                <PopoverContent
                    side="right"
                    align="start"
                    class="max-h-[70vh] w-[26rem] max-w-[calc(100vw-2rem)]
                           overflow-y-auto text-left text-[11px] leading-relaxed"
                >
                    <EditorHelp />
                </PopoverContent>
            </Popover>
        </header>
        <ScrollArea class="min-h-0 flex-1">
            <div class="grid gap-2 p-2 pr-3.5">
                <section
                    v-for="section in sections"
                    :key="section.key"
                    class="overflow-hidden rounded-[10px] border bg-card"
                    :class="section.plugin ? 'border-accent-blue/40' : ''"
                >
                    <TooltipHint
                        :text="section.plugin
                            ? t('pipeline.pluginVersion', { version: section.plugin.version })
                            : ''"
                        align="start"
                    >
                    <h3
                        class="flex items-center gap-1.5 border-b px-3 py-1.5
                               text-xs font-semibold text-muted-foreground"
                    >
                        <span class="min-w-0 flex-1 truncate">
                            {{ section.plugin
                                ? section.plugin.name
                                : groupLabel(section.group ?? "") }}
                        </span>
                        <!-- Which steps leave with the plugin, said on
                             the block rather than on every row. -->
                        <span
                            v-if="section.plugin"
                            class="shrink-0 rounded-[6px] bg-accent-blue/15 px-1.5 py-px
                                   text-[10px] font-medium text-accent-blue-ink"
                        >
                            {{ t("pipeline.pluginBadge") }}
                        </span>
                    </h3>
                    </TooltipHint>
                    <ul class="divide-y">
                        <li v-for="spec in section.specs" :key="spec.kind">
                            <TooltipHint
                                :text="kindDescription(spec.kind)"
                                side="right"
                                align="start"
                            >
                            <button
                                class="flex w-full items-center gap-2 px-3 py-2 text-left text-sm hover:bg-accent hover:text-accent-foreground"
                                @click="emit('add', spec.kind)"
                            >
                                <span class="min-w-0 flex-1 truncate">
                                    {{ kindLabel(spec.kind) }}
                                </span>
                                <span
                                    class="shrink-0 rounded-[6px] bg-muted px-1.5 py-px text-[11px] text-foreground/70"
                                >
                                    {{ contentTypeName(store.byContentType[spec.input_type], locale, spec.input_type) }}
                                </span>
                            </button>
                            </TooltipHint>
                        </li>
                    </ul>
                </section>
            </div>
        </ScrollArea>
    </aside>
</template>
