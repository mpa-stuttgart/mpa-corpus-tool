<script setup lang="ts">
import { computed, ref, watch } from "vue";
import { useI18n } from "vue-i18n";
import { Loader2 } from "@lucide/vue";
import { Button } from "@/components/ui/button";
import { Input } from "@/components/ui/input";
import { Label } from "@/components/ui/label";
import { Textarea } from "@/components/ui/textarea";
import { useAuthStore } from "@/stores/auth";
import { useGroupsStore } from "@/stores/groups";
import GroupComparison from "./GroupComparison.vue";
import HoldingsEditor from "./HoldingsEditor.vue";

/**
 * The tab Settings of the group page (2026-12-14): what the group is and
 * what it allows, for its admins. Its name and description, which it had to
 * ask the global admin for before; whether its members compare; and the
 * description of its holdings, which every research and pipeline prompt of
 * the group carries. Making and deleting a group stay the global admin's.
 *
 * Name and description save on a button: a name is seen by everybody in the
 * group, in the rail and the page title, and a half-typed one must not be.
 * The switch saves as it is flipped; the holdings description saves after it
 * said what it computes again (`HoldingsEditor`).
 */
const props = defineProps<{ groupId: number }>();

const { t } = useI18n();
const store = useGroupsStore();
const auth = useAuthStore();

const stored = ref<{ name: string; description: string } | null>(null);
const name = ref("");
const description = ref("");
const saving = ref(false);
const saved = ref(false);
const error = ref<string>();

watch(() => props.groupId, async (id) => {
    stored.value = null;
    saved.value = false;
    const got = await store.detail(id);
    if (props.groupId !== id) return;
    if (!got) {
        error.value = store.error;
        return;
    }
    stored.value = { name: got.name, description: got.description ?? "" };
    name.value = stored.value.name;
    description.value = stored.value.description;
    error.value = undefined;
}, { immediate: true });

const changed = computed(() => stored.value !== null
    && (name.value.trim() !== stored.value.name
        || description.value.trim() !== stored.value.description.trim()));

function edit(): void {
    saved.value = false;
}

async function save(): Promise<void> {
    const id = props.groupId;
    const next = { name: name.value.trim(), description: description.value.trim() };
    if (!next.name || !changed.value || saving.value) return;
    saving.value = true;
    try {
        const ok = await store.update(id, {
            name: next.name, description: next.description || null,
        });
        if (!ok) {
            error.value = store.error;
            return;
        }
        stored.value = next;
        name.value = next.name;
        description.value = next.description;
        saved.value = true;
        error.value = undefined;
        // The page title and the group switcher read the name from `me`.
        await auth.checkAuth();
    } finally {
        saving.value = false;
    }
}

function discard(): void {
    if (!stored.value) return;
    name.value = stored.value.name;
    description.value = stored.value.description;
    error.value = undefined;
}
</script>

<template>
    <div class="grid gap-8" data-group-settings>
        <form class="grid gap-3" data-group-identity @submit.prevent="save">
            <h3 class="flex items-center gap-2 text-xs font-medium text-muted-foreground">
                {{ t("groups.settings.identity") }}
                <Loader2 v-if="saving || stored === null" class="size-3.5 animate-spin" />
                <span v-else-if="saved" class="font-normal" data-group-identity-saved>
                    {{ t("groups.settings.saved") }}
                </span>
            </h3>
            <div class="grid gap-1.5">
                <Label for="group-settings-name">{{ t("groups.name") }}</Label>
                <Input
                    id="group-settings-name"
                    v-model="name"
                    :disabled="stored === null"
                    :placeholder="t('groups.namePlaceholder')"
                    data-group-name
                    @input="edit"
                />
            </div>
            <div class="grid gap-1.5">
                <Label for="group-settings-description">{{ t("groups.description") }}</Label>
                <Textarea
                    id="group-settings-description"
                    v-model="description"
                    :rows="2"
                    :disabled="stored === null"
                    :placeholder="t('groups.descriptionPlaceholder')"
                    data-group-description
                    @input="edit"
                />
                <span class="text-xs text-muted-foreground">{{ t("groups.settings.descriptionHint") }}</span>
            </div>
            <p v-if="error" class="text-sm text-destructive" role="alert">{{ error }}</p>
            <div v-if="changed" class="flex flex-wrap items-center gap-2">
                <Button type="submit" size="sm" :disabled="!name.trim() || saving">
                    {{ t("groups.save") }}
                </Button>
                <Button type="button" variant="ghost" size="sm" :disabled="saving" @click="discard">
                    {{ t("groups.prompts.holdingsDiscard") }}
                </Button>
            </div>
        </form>

        <GroupComparison :group-id="groupId" />

        <section class="grid gap-3" data-group-holdings>
            <div class="grid gap-1">
                <h3 class="text-xs font-medium text-muted-foreground">{{ t("groups.settings.holdings") }}</h3>
                <p class="text-sm text-muted-foreground">{{ t("groups.settings.holdingsIntro") }}</p>
            </div>
            <HoldingsEditor :group-id="groupId" />
        </section>
    </div>
</template>
