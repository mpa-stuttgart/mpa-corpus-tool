<script setup lang="ts">
import { computed } from "vue";
import { useI18n } from "vue-i18n";
import { Moon, Sun } from "@lucide/vue";
import { Button } from "@/components/ui/button";
import { ScrollArea } from "@/components/ui/scroll-area";
import { useSettingsStore } from "@/stores/settings";
import SgSection from "./SgSection.vue";
import SgSwatch from "./SgSwatch.vue";
import SgControls from "./sections/SgControls.vue";
import SgGeometry from "./sections/SgGeometry.vue";
import SgPatterns from "./sections/SgPatterns.vue";
import SgSurfaces from "./sections/SgSurfaces.vue";
import SgTypography from "./sections/SgTypography.vue";
import { ALL_TOKENS, COLOR_GROUPS } from "./tokens";
import { useTokenValues } from "./useTokenValues";

/**
 * The house styleguide: the tokens, the type scale, the measurements, the
 * primitives and the compositions this application is made of.
 *
 * It is a page inside the app rather than a document beside it, for one
 * reason: every specimen below is the real component reading the real tokens,
 * so it cannot describe a system the app no longer has. `tokens.test.ts` holds
 * up the half that is prose — a token without a catalogue entry fails the
 * suite.
 *
 * Reachable at `/styleguide`, for everyone and without an account: the house
 * style is the reference for reports and interfaces beyond this repo, so it
 * must not need a checkout to read. The rail has no button for it
 * (`SidebarRail.vue`): it is not a surface of the tool. Like every other page, its text lives in the i18n
 * catalogues (`styleguide.*`), so it reads in whichever language the
 * interface is set to — sample content included.
 */

const { t } = useI18n();
const settings = useSettingsStore();
const values = useTokenValues(() => ALL_TOKENS.map((token) => token.name));

const NAV = computed(() => [
    { id: "grundsaetze", title: t("styleguide.principles.title") },
    ...COLOR_GROUPS.map((g) => ({ id: g.id, title: t(g.titleKey) })),
    { id: "flaechen", title: t("styleguide.surfaces.title") },
    { id: "typografie", title: t("styleguide.typography.title") },
    { id: "masse", title: t("styleguide.geometry.title") },
    { id: "bedienelemente", title: t("styleguide.controls.title") },
    { id: "muster", title: t("styleguide.patterns.title") },
]);

// The page scrolls inside a ScrollArea, not in the window, so a plain `#id`
// link would put a hash into the route for nothing. scrollIntoView finds the
// scrolling ancestor by itself.
function jump(id: string) {
    document.getElementById(id)?.scrollIntoView({ behavior: "smooth", block: "start" });
}

const PRINCIPLES = computed(() => [
    { title: t("styleguide.principles.tokens.title"), body: t("styleguide.principles.tokens.body") },
    { title: t("styleguide.principles.bothModes.title"), body: t("styleguide.principles.bothModes.body") },
    { title: t("styleguide.principles.rows.title"), body: t("styleguide.principles.rows.body") },
    { title: t("styleguide.principles.textRanks.title"), body: t("styleguide.principles.textRanks.body") },
    { title: t("styleguide.principles.noTitle.title"), body: t("styleguide.principles.noTitle.body") },
    { title: t("styleguide.principles.scrollArea.title"), body: t("styleguide.principles.scrollArea.body") },
    { title: t("styleguide.principles.noEmoji.title"), body: t("styleguide.principles.noEmoji.body") },
    { title: t("styleguide.principles.hideNothing.title"), body: t("styleguide.principles.hideNothing.body") },
    { title: t("styleguide.principles.citations.title"), body: t("styleguide.principles.citations.body") },
]);
</script>

<template>
    <div class="flex h-full w-full flex-col">
        <header class="flex flex-col gap-2 px-3 py-1.5">
            <div class="flex flex-wrap items-center gap-3">
                <div class="min-w-0">
                    <h1 class="text-sm leading-tight font-semibold">{{ t("styleguide.title") }}</h1>
                    <p class="text-xs leading-tight text-muted-foreground">
                        {{ t("styleguide.lead") }}
                    </p>
                </div>
                <div class="flex-1" />
                <Button variant="outline" size="sm" @click="settings.toggleTheme()">
                    <component :is="settings.isDark ? Sun : Moon" />
                    {{ settings.isDark ? t("styleguide.lightMode") : t("styleguide.darkMode") }}
                </Button>
            </div>
            <!-- Named, because the rail is a <nav> too and two unnamed ones
                 are indistinguishable to anyone navigating by landmark. -->
            <nav :aria-label="t('styleguide.sections')" class="flex flex-wrap gap-1">
                <Button
                    v-for="item in NAV"
                    :key="item.id"
                    variant="ghost"
                    size="xs"
                    @click="jump(item.id)"
                >
                    {{ item.title }}
                </Button>
            </nav>
        </header>
        <div class="sheet flex min-h-0 w-full flex-1 flex-col">

            <ScrollArea class="min-h-0 flex-1">
                <SgSection
                    id="grundsaetze"
                    :title="t('styleguide.principles.title')"
                    :lead="t('styleguide.principles.lead')"
                >
                    <div class="grid gap-x-8 gap-y-0 md:grid-cols-2">
                        <div
                            v-for="p in PRINCIPLES"
                            :key="p.title"
                            class="border-b py-3 last:border-b-0"
                        >
                            <p class="text-xs font-medium">{{ p.title }}</p>
                            <p class="mt-0.5 text-xs leading-relaxed text-muted-foreground">
                                {{ p.body }}
                            </p>
                        </div>
                    </div>
                </SgSection>

                <!-- One chapter per token group; the catalogue in tokens.ts is the
                     order, and tokens.test.ts guarantees it is complete. -->
                <SgSection
                    v-for="group in COLOR_GROUPS"
                    :id="group.id"
                    :key="group.id"
                    :title="t(group.titleKey)"
                    :lead="t(group.leadKey)"
                >
                    <SgSwatch
                        v-for="token in group.tokens"
                        :key="token.name"
                        :token="token"
                        :value="values[token.name] ?? ''"
                    />
                </SgSection>

                <SgSection
                    id="flaechen"
                    :title="t('styleguide.surfaces.title')"
                    :lead="t('styleguide.surfaces.lead')"
                >
                    <SgSurfaces />
                </SgSection>

                <SgSection
                    id="typografie"
                    :title="t('styleguide.typography.title')"
                    :lead="t('styleguide.typography.lead')"
                >
                    <SgTypography />
                </SgSection>

                <SgSection
                    id="masse"
                    :title="t('styleguide.geometry.title')"
                    :lead="t('styleguide.geometry.lead')"
                >
                    <SgGeometry />
                </SgSection>

                <SgSection
                    id="bedienelemente"
                    :title="t('styleguide.controls.title')"
                    :lead="t('styleguide.controls.lead')"
                >
                    <SgControls />
                </SgSection>

                <SgSection
                    id="muster"
                    :title="t('styleguide.patterns.title')"
                    :lead="t('styleguide.patterns.lead')"
                >
                    <SgPatterns />
                </SgSection>
            </ScrollArea>
        </div>
    </div>
</template>
