<script setup lang="ts">
import { computed } from "vue";
import { I18nT, useI18n } from "vue-i18n";
import { FileText, MoreHorizontal, Plus, Search, Star } from "@lucide/vue";
import SgSpecimen from "../SgSpecimen.vue";
import FilterBadge from "@/components/filters/FilterBadge.vue";
import { Button, TooltipButton } from "@/components/ui/button";
import { Input } from "@/components/ui/input";
import { ScrollArea } from "@/components/ui/scroll-area";

/**
 * The compositions — the level at which a new surface actually looks like this
 * app or does not. Anyone building a view starts here and reaches for the
 * primitives afterwards.
 */

const { t } = useI18n();

const ROWS = computed(() => [
    {
        title: t("styleguide.patterns.listRow.first.title"),
        meta: t("styleguide.patterns.listRow.first.meta"),
    },
    {
        title: t("styleguide.patterns.listRow.second.title"),
        meta: t("styleguide.patterns.listRow.second.meta"),
    },
]);
</script>

<template>
    <SgSpecimen
        :title="t('styleguide.patterns.pageHeader.title')"
        :note="t('styleguide.patterns.pageHeader.note')"
        code="flex flex-wrap items-center gap-3 border-b px-4 py-3"
        bare
    >
        <div class="overflow-hidden rounded-md border bg-background">
            <header class="flex flex-wrap items-center gap-3 border-b px-4 py-3">
                <FileText class="size-4 shrink-0 text-muted-foreground" />
                <p class="text-sm font-medium">{{ t("styleguide.patterns.pageHeader.reports") }}</p>
                <span class="text-xs text-muted-foreground">
                    {{ t("styleguide.patterns.pageHeader.count") }}
                </span>
                <div class="flex-1" />
                <Input class="h-8 w-48" :placeholder="t('styleguide.patterns.pageHeader.search')" />
                <Button size="sm"><Plus />{{ t("styleguide.patterns.pageHeader.add") }}</Button>
            </header>
            <div class="px-4 py-6 text-center text-xs text-muted-foreground">
                {{ t("styleguide.sample.content") }}
            </div>
        </div>
    </SgSpecimen>

    <SgSpecimen
        :title="t('styleguide.patterns.listRow.title')"
        :note="t('styleguide.patterns.listRow.note')"
        code="group flex items-center gap-3 px-4 py-2.5 hover:bg-accent/50"
        bare
    >
        <div class="overflow-hidden rounded-md border bg-background">
            <div
                v-for="row in ROWS"
                :key="row.title"
                class="group flex items-center gap-3 border-b px-4 py-2.5 last:border-b-0 hover:bg-accent/50"
            >
                <FileText class="size-4 shrink-0 text-muted-foreground" />
                <div class="min-w-0 flex-1">
                    <p class="truncate text-sm leading-tight font-medium">{{ row.title }}</p>
                    <p class="truncate text-xs leading-tight text-muted-foreground">{{ row.meta }}</p>
                </div>
                <div class="flex shrink-0 items-center gap-1 opacity-0 group-hover:opacity-100">
                    <TooltipButton variant="ghost" size="icon-sm" :tooltip="t('styleguide.sample.bookmark')">
                        <Star />
                    </TooltipButton>
                    <TooltipButton variant="ghost" size="icon-sm" :tooltip="t('styleguide.sample.more')">
                        <MoreHorizontal />
                    </TooltipButton>
                </div>
            </div>
        </div>
    </SgSpecimen>

    <SgSpecimen
        :title="t('styleguide.patterns.filterPill.title')"
        :note="t('styleguide.patterns.filterPill.note')"
        code="<FilterBadge :chips=… />"
    >
        <FilterBadge :label="t('styleguide.patterns.filterPill.method')" :chips="[]" />
        <FilterBadge
            :label="t('styleguide.patterns.filterPill.method')"
            :chips="[t('styleguide.sample.tensileTest'), t('styleguide.sample.hardnessTest')]"
        />
        <FilterBadge
            :label="t('styleguide.patterns.filterPill.year')"
            :chips="['2019', '2020', '2021', '2022']"
        />
    </SgSpecimen>

    <SgSpecimen
        :title="t('styleguide.patterns.citations.title')"
        :note="t('styleguide.patterns.citations.note')"
        code=".citation · .reference-badge"
        bare
    >
        <div class="flex flex-col gap-3">
            <div class="agent-md max-w-prose rounded-md border bg-background p-3">
                <p>
                    {{ t("styleguide.patterns.citations.answer") }}
                    <span class="citation">1</span> <span class="citation">2</span>.
                </p>
            </div>
            <div class="flex justify-end">
                <I18nT
                    keypath="styleguide.patterns.citations.question"
                    tag="div"
                    scope="global"
                    class="max-w-[85%] rounded-2xl rounded-br-sm bg-primary px-3 py-2 text-sm text-primary-foreground"
                >
                    <template #report>
                        <span class="reference-badge">
                            {{ t("styleguide.patterns.citations.report") }}
                        </span>
                    </template>
                </I18nT>
            </div>
        </div>
    </SgSpecimen>

    <SgSpecimen
        :title="t('styleguide.patterns.empty.title')"
        :note="t('styleguide.patterns.empty.note')"
        code="text-sm text-muted-foreground · text-xs text-destructive"
        bare
    >
        <div class="flex flex-col gap-3">
            <div class="rounded-md border bg-background px-4 py-8 text-center">
                <p class="text-sm text-muted-foreground">
                    {{ t("styleguide.patterns.empty.noReports") }}
                </p>
            </div>
            <div class="rounded-md border bg-background">
                <p class="border-b px-4 py-2 text-xs text-destructive">
                    {{ t("styleguide.patterns.empty.error") }}
                </p>
                <p class="px-4 py-6 text-center text-xs text-muted-foreground">
                    {{ t("styleguide.sample.content") }}
                </p>
            </div>
        </div>
    </SgSpecimen>

    <SgSpecimen
        :title="t('styleguide.patterns.scrolling.title')"
        :note="t('styleguide.patterns.scrolling.note')"
        code="<ScrollArea class=&quot;min-h-0 flex-1&quot;>"
        bare
    >
        <ScrollArea class="h-28 max-w-md rounded-md border bg-background">
            <div class="p-3 text-xs">
                <p v-for="n in 12" :key="n" class="py-0.5 text-muted-foreground">
                    {{ t("styleguide.patterns.scrolling.line", { n }) }}
                </p>
            </div>
        </ScrollArea>
    </SgSpecimen>

    <SgSpecimen
        :title="t('styleguide.patterns.headerTools.title')"
        :note="t('styleguide.patterns.headerTools.note')"
        code='variant="ghost" size="icon-sm"'
        bare
    >
        <div class="overflow-hidden rounded-md border">
            <header class="flex h-11 items-center gap-2 border-b border-seam bg-panel-header px-3">
                <Search class="size-4 shrink-0 text-muted-foreground" />
                <p class="min-w-0 flex-1 truncate text-sm font-medium">
                    {{ t("styleguide.sample.sources") }}
                </p>
                <div class="flex shrink-0 items-center gap-1">
                    <TooltipButton variant="ghost" size="icon-sm" :tooltip="t('styleguide.sample.bookmark')">
                        <Star />
                    </TooltipButton>
                    <TooltipButton variant="ghost" size="icon-sm" :tooltip="t('styleguide.sample.more')">
                        <MoreHorizontal />
                    </TooltipButton>
                </div>
            </header>
            <div class="bg-background px-3 py-4 text-xs text-muted-foreground">
                {{ t("styleguide.sample.body") }}
            </div>
        </div>
    </SgSpecimen>
</template>
