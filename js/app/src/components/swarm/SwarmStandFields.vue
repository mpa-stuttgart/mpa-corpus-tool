<script setup lang="ts">
import { computed } from "vue";
import { useI18n } from "vue-i18n";
import { standFields } from "@/lib/swarmStand";

/**
 * Where a worker stands when it takes stock (2026-11-29): what it has, what
 * is open, what it tries next and why — its three lines under the page's own
 * labels, or its text as it came where it did not keep to them.
 */
const props = defineProps<{ text: string }>();

const { t } = useI18n();
const fields = computed(() => standFields(props.text));
</script>

<template>
    <dl
        v-if="fields"
        class="grid grid-cols-[auto_minmax(0,1fr)] gap-x-2 gap-y-0.5"
        data-stand-fields
    >
        <template v-if="fields.have">
            <dt class="text-muted-foreground">{{ t("agent.swarm.stand.have") }}</dt>
            <dd class="break-words text-foreground/90" data-stand-have>{{ fields.have }}</dd>
        </template>
        <template v-if="fields.open">
            <dt class="text-muted-foreground">{{ t("agent.swarm.stand.open") }}</dt>
            <dd class="break-words text-foreground/90" data-stand-open>{{ fields.open }}</dd>
        </template>
        <template v-if="fields.next">
            <dt class="text-muted-foreground">{{ t("agent.swarm.stand.next") }}</dt>
            <dd class="break-words text-foreground/90" data-stand-next>{{ fields.next }}</dd>
        </template>
    </dl>
    <p
        v-else-if="text"
        class="break-words whitespace-pre-line text-foreground/90"
        data-stand-text
    >{{ text }}</p>
</template>
