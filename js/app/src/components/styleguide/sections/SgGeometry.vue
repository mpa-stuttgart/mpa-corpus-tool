<script setup lang="ts">
import { computed, onMounted, ref } from "vue";
import { useI18n } from "vue-i18n";
import { useSettingsStore } from "@/stores/settings";
import SgSpecimen from "../SgSpecimen.vue";

/**
 * Measurements. The radii come out of one token, the control heights out of
 * the button variants — both are shown resolved, so a change to `--radius`
 * moves the numbers on this page too.
 */

const { t } = useI18n();

// Only needed to keep the reads honest if a theme ever changes the base size.
useSettingsStore();

const rootPx = ref(16);
const basePx = ref(10);

onMounted(() => {
    const style = getComputedStyle(document.documentElement);
    rootPx.value = parseFloat(style.fontSize) || 16;
    const radius = style.getPropertyValue("--radius").trim();
    // `--radius` is authored in rem; resolve it against the root size rather
    // than assuming the browser default.
    basePx.value = radius.endsWith("rem")
        ? parseFloat(radius) * rootPx.value
        : parseFloat(radius) || 10;
});

const RADII = computed(() => [
    { cls: "rounded-sm", px: basePx.value - 4, use: t("styleguide.geometry.radii.sm") },
    { cls: "rounded-md", px: basePx.value - 2, use: t("styleguide.geometry.radii.md") },
    { cls: "rounded-lg", px: basePx.value, use: t("styleguide.geometry.radii.lg") },
    { cls: "rounded-xl", px: basePx.value + 4, use: t("styleguide.geometry.radii.xl") },
    { cls: "rounded-full", px: null, use: t("styleguide.geometry.radii.full") },
]);

const HEIGHTS = computed(() => [
    { cls: "h-6", px: 24, use: t("styleguide.geometry.heights.h6") },
    { cls: "h-8", px: 32, use: t("styleguide.geometry.heights.h8") },
    { cls: "h-9", px: 36, use: t("styleguide.geometry.heights.h9") },
    { cls: "h-10", px: 40, use: t("styleguide.geometry.heights.h10") },
    { cls: "h-11", px: 44, use: t("styleguide.geometry.heights.h11") },
]);
</script>

<template>
    <SgSpecimen
        :title="t('styleguide.geometry.radii.title')"
        :note="t('styleguide.geometry.radii.note', { px: basePx })"
        code="rounded-sm/md/lg/xl"
        bare
    >
        <div class="flex flex-wrap gap-4">
            <div v-for="r in RADII" :key="r.cls" class="w-36">
                <div :class="['h-14 w-full border bg-secondary', r.cls]" />
                <p class="mt-1 font-mono text-[11px]">
                    {{ r.cls }}
                    <span v-if="r.px !== null" class="text-muted-foreground">{{ r.px }} px</span>
                </p>
                <p class="text-[11px] leading-relaxed text-muted-foreground">{{ r.use }}</p>
            </div>
        </div>
    </SgSpecimen>

    <SgSpecimen
        :title="t('styleguide.geometry.heights.title')"
        :note="t('styleguide.geometry.heights.note')"
        code="h-6 · h-8 · h-9 · h-10 · h-11"
        bare
    >
        <div class="flex flex-col gap-2">
            <div v-for="h in HEIGHTS" :key="h.cls" class="flex items-center gap-3">
                <div :class="[h.cls, 'w-20 shrink-0 rounded-md border bg-secondary']" />
                <code class="w-24 shrink-0 font-mono text-[11px]"
                    >{{ h.cls }} · {{ h.px }}</code
                >
                <span class="text-xs text-muted-foreground">{{ h.use }}</span>
            </div>
        </div>
    </SgSpecimen>

    <SgSpecimen
        :title="t('styleguide.geometry.icons.title')"
        :note="t('styleguide.geometry.icons.note')"
        code="size-3 · size-4 · size-5"
        bare
    >
        <div class="flex flex-col gap-2 text-xs">
            <p>
                <code class="font-mono">size-3</code> — 12 px,
                {{ t("styleguide.geometry.icons.size3") }}
            </p>
            <p>
                <code class="font-mono">size-4</code> — 16 px,
                {{ t("styleguide.geometry.icons.size4") }}
            </p>
            <p>
                <code class="font-mono">size-5</code> — 20 px,
                {{ t("styleguide.geometry.icons.size5") }}
            </p>
        </div>
    </SgSpecimen>

    <SgSpecimen
        :title="t('styleguide.geometry.padding.title')"
        :note="t('styleguide.geometry.padding.note')"
        code="px-4 py-3 · px-4 py-2.5 · px-3"
        bare
    >
        <div class="overflow-hidden rounded-md border bg-background">
            <header class="border-b px-4 py-3">
                <p class="text-sm font-medium">
                    {{ t("styleguide.geometry.padding.pageHeader") }} — px-4 py-3
                </p>
            </header>
            <div class="border-b px-4 py-2.5 text-xs">
                {{ t("styleguide.geometry.padding.listRow") }} — px-4 py-2.5
            </div>
            <div class="px-4 py-2.5 text-xs">
                {{ t("styleguide.geometry.padding.listRow") }} — px-4 py-2.5
            </div>
        </div>
    </SgSpecimen>
</template>
