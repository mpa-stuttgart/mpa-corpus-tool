<script setup lang="ts">
import { useI18n } from "vue-i18n";
import { FileText, Search, X } from "@lucide/vue";
import { BrandMark } from "@/components/brandMark";
import SgSpecimen from "../SgSpecimen.vue";

/**
 * The spatial model, shown rather than described: chrome lies on the desk, and
 * content lies on it in sheets (.sheet — rounded corners, a hairline edge, a
 * whisper of shadow). What separates two sheets is the groove of desk between
 * them plus each sheet's own edge. Getting this wrong is the most common way a
 * new surface stops looking like the app — usually by covering the desk with
 * its own --background, which is what every full page here did until
 * 2026-09-01.
 */

const { t } = useI18n();
</script>

<template>
    <SgSpecimen
        :title="t('styleguide.surfaces.workbench.title')"
        :note="t('styleguide.surfaces.workbench.note')"
        code="bg-desk / gap-1.5 p-1.5 / sheet"
        bare
    >
        <div class="flex h-60 overflow-hidden rounded-lg border bg-desk">
            <div
                class="flex w-12 shrink-0 flex-col items-center gap-1 bg-sidebar p-1.5"
            >
                <div class="flex size-9 items-center justify-center rounded-md bg-sidebar-accent">
                    <BrandMark class="size-5" />
                </div>
                <div class="flex size-9 items-center justify-center rounded-md text-muted-foreground">
                    <FileText class="size-5" />
                </div>
            </div>
            <!-- Groove plus edge is the whole trick: 6 px of desk between the
                 sheets, each sheet carrying its own hairline edge — and not
                 one border drawn between them. -->
            <div class="flex min-w-0 flex-1 gap-1.5 p-1.5 pl-0">
                <div
                    v-for="col in [
                        t('styleguide.sample.sources'),
                        t('styleguide.surfaces.workbench.report'),
                        t('styleguide.surfaces.workbench.research'),
                    ]"
                    :key="col"
                    class="sheet flex min-w-0 flex-1 flex-col"
                >
                    <header
                        class="flex h-11 shrink-0 items-center gap-2 border-b border-seam bg-panel-header px-3"
                    >
                        <Search class="size-4 shrink-0 text-muted-foreground" />
                        <p class="min-w-0 flex-1 truncate text-sm leading-tight font-medium">
                            {{ col }}
                        </p>
                        <X class="size-4 shrink-0 text-muted-foreground" />
                    </header>
                    <div class="flex-1 p-3 text-xs text-muted-foreground">
                        {{ t("styleguide.surfaces.workbench.columnBody") }}
                    </div>
                </div>
            </div>
        </div>
    </SgSpecimen>

    <SgSpecimen
        :title="t('styleguide.surfaces.groove.title')"
        :note="t('styleguide.surfaces.groove.note')"
        code="flex gap-1.5 p-1.5 bg-desk / sheet"
        bare
    >
        <div class="flex gap-4">
            <div class="flex-1">
                <div class="flex h-20 gap-1.5 overflow-hidden rounded-md border bg-desk p-1.5">
                    <div class="sheet flex-1" />
                    <div class="sheet flex-1" />
                </div>
                <p class="mt-1 text-[11px] text-house-in">
                    {{ t("styleguide.surfaces.groove.right") }}
                </p>
            </div>
            <div class="flex-1">
                <div class="flex h-20 gap-2 overflow-hidden rounded-md border bg-background p-1">
                    <div class="flex-1 rounded border bg-background" />
                    <div class="flex-1 rounded border bg-background" />
                </div>
                <p class="mt-1 text-[11px] text-muted-foreground">
                    {{ t("styleguide.surfaces.groove.wrong") }}
                </p>
            </div>
        </div>
    </SgSpecimen>

    <SgSpecimen
        :title="t('styleguide.surfaces.page.title')"
        :note="t('styleguide.surfaces.page.note')"
        :code="t('styleguide.surfaces.page.code')"
        bare
    >
        <div class="flex h-48 flex-col overflow-hidden rounded-lg border bg-desk p-1.5">
            <header class="flex min-h-11 shrink-0 items-center gap-2 px-2.5 py-1.5">
                <FileText class="size-4 shrink-0 text-muted-foreground" />
                <p class="text-sm leading-tight font-medium">
                    {{ t("styleguide.surfaces.page.name") }}
                </p>
                <p class="text-[11px] text-muted-foreground">
                    {{ t("styleguide.surfaces.page.fact") }}
                </p>
            </header>
            <div class="sheet min-h-0 flex-1 p-3 text-xs text-muted-foreground">
                {{ t("styleguide.surfaces.page.body") }}
            </div>
        </div>
    </SgSpecimen>

    <SgSpecimen
        :title="t('styleguide.surfaces.band.title')"
        :note="t('styleguide.surfaces.band.note')"
        code="h-11 border-b border-seam bg-panel-header px-3"
        bare
    >
        <div class="overflow-hidden rounded-md border">
            <header
                class="flex h-11 items-center gap-2 border-b border-seam bg-panel-header px-3"
            >
                <FileText class="size-4 shrink-0 text-muted-foreground" />
                <div class="min-w-0 flex-1">
                    <p class="truncate text-sm leading-tight font-medium">
                        {{ t("styleguide.surfaces.band.columnTitle") }}
                    </p>
                    <p class="truncate text-xs leading-tight text-muted-foreground">
                        {{ t("styleguide.surfaces.band.columnSubtitle") }}
                    </p>
                </div>
            </header>
            <div class="bg-background p-3 text-xs text-muted-foreground">
                {{ t("styleguide.sample.body") }}
            </div>
        </div>
    </SgSpecimen>

    <SgSpecimen
        :title="t('styleguide.surfaces.seam.title')"
        :note="t('styleguide.surfaces.seam.note')"
        code="border-seam · border"
        bare
    >
        <div class="flex flex-col gap-3">
            <div class="rounded-md border">
                <div class="border-b border-seam bg-panel-header px-3 py-2 text-xs">
                    {{ t("styleguide.surfaces.seam.seam") }}
                </div>
                <div class="bg-background px-3 py-2 text-xs text-muted-foreground">
                    {{ t("styleguide.surfaces.seam.seamBody") }}
                </div>
            </div>
            <div class="rounded-md border bg-background">
                <div class="border-b px-3 py-2 text-xs">
                    {{ t("styleguide.surfaces.seam.line") }}
                </div>
                <div class="px-3 py-2 text-xs text-muted-foreground">
                    {{ t("styleguide.surfaces.seam.lineBody") }}
                </div>
            </div>
        </div>
    </SgSpecimen>
</template>
