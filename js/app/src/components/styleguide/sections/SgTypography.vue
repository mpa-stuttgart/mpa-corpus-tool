<script setup lang="ts">
import { onMounted, ref } from "vue";
import { I18nT, useI18n } from "vue-i18n";
import SgSpecimen from "../SgSpecimen.vue";

/**
 * The type scale is short on purpose: three sizes, three weights, two line
 * heights. Everything in the app is built from those — a fourth size is a sign
 * that a hierarchy is being solved with type instead of with layout.
 */

// Read rather than restated: no font is declared in index.css, so the stack is
// whatever Tailwind's default resolves to on this machine, and writing it down
// here would only be true until that changes.
const { t } = useI18n();
const family = ref("");
onMounted(() => {
    family.value = getComputedStyle(document.body).fontFamily;
});
</script>

<template>
    <SgSpecimen
        :title="t('styleguide.typography.family.title')"
        :note="t('styleguide.typography.family.note')"
        bare
    >
        <p class="text-sm">{{ t("styleguide.typography.family.sample") }}</p>
        <p class="mt-1 font-mono text-[11px] break-words text-muted-foreground">{{ family }}</p>
        <p class="mt-3 font-mono text-sm">
            0123456789 · {{ t("styleguide.typography.family.mono") }}
        </p>
    </SgSpecimen>

    <SgSpecimen
        :title="t('styleguide.typography.sizes.title')"
        :note="t('styleguide.typography.sizes.note')"
        code="text-base · text-sm · text-xs"
        bare
    >
        <div class="flex flex-col gap-2">
            <div class="flex items-baseline gap-3 border-b pb-2">
                <code class="w-20 shrink-0 font-mono text-[11px] text-muted-foreground">text-base</code>
                <span class="text-base">16 px — {{ t("styleguide.typography.sizes.base") }}</span>
            </div>
            <div class="flex items-baseline gap-3 border-b pb-2">
                <code class="w-20 shrink-0 font-mono text-[11px] text-muted-foreground">text-sm</code>
                <span class="text-sm">14 px — {{ t("styleguide.typography.sizes.sm") }}</span>
            </div>
            <div class="flex items-baseline gap-3">
                <code class="w-20 shrink-0 font-mono text-[11px] text-muted-foreground">text-xs</code>
                <span class="text-xs">12 px — {{ t("styleguide.typography.sizes.xs") }}</span>
            </div>
        </div>
    </SgSpecimen>

    <SgSpecimen
        :title="t('styleguide.typography.weights.title')"
        :note="t('styleguide.typography.weights.note')"
        code="font-normal · font-medium · font-semibold"
        bare
    >
        <div class="flex flex-col gap-1 text-sm">
            <p class="font-normal">font-normal — {{ t("styleguide.typography.weights.normal") }}</p>
            <p class="font-medium">font-medium — {{ t("styleguide.typography.weights.medium") }}</p>
            <p class="font-semibold">
                font-semibold — {{ t("styleguide.typography.weights.semibold") }}
            </p>
        </div>
    </SgSpecimen>

    <SgSpecimen
        :title="t('styleguide.typography.leading.title')"
        :note="t('styleguide.typography.leading.note')"
        code="leading-tight · leading-relaxed"
        bare
    >
        <div class="flex flex-col gap-3">
            <div>
                <p class="text-sm leading-tight font-medium">
                    {{ t("styleguide.typography.leading.reportTitle") }}
                </p>
                <p class="text-xs leading-tight text-muted-foreground">
                    {{ t("styleguide.typography.leading.reportMeta") }}
                </p>
            </div>
            <p class="max-w-prose text-sm leading-relaxed">
                {{ t("styleguide.typography.leading.paragraph") }}
            </p>
        </div>
    </SgSpecimen>

    <SgSpecimen
        :title="t('styleguide.typography.ranks.title')"
        :note="t('styleguide.typography.ranks.note')"
        code="text-foreground · text-muted-foreground"
        bare
    >
        <p class="text-sm">{{ t("styleguide.typography.ranks.first") }}</p>
        <p class="text-xs text-muted-foreground">
            {{ t("styleguide.typography.ranks.second") }}
        </p>
    </SgSpecimen>

    <SgSpecimen
        :title="t('styleguide.typography.answer.title')"
        :note="t('styleguide.typography.answer.note')"
        code=".agent-md"
        bare
    >
        <div class="agent-md max-w-prose rounded-md border bg-background p-3">
            <h2>{{ t("styleguide.typography.answer.heading") }}</h2>
            <p>
                {{ t("styleguide.typography.answer.finding") }}
                <span class="citation">1</span> <span class="citation">2</span>.
            </p>
            <ul>
                <li>{{ t("styleguide.typography.answer.material") }}</li>
                <li>{{ t("styleguide.typography.answer.temperature") }}</li>
            </ul>
            <blockquote>{{ t("styleguide.typography.answer.quote") }}</blockquote>
            <pre><code>R_m = F_max / S_0</code></pre>
            <I18nT keypath="styleguide.typography.answer.inlineCode" tag="p" scope="global">
                <template #code><code>needs_ocr</code></template>
            </I18nT>
        </div>
    </SgSpecimen>
</template>
