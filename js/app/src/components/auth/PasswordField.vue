<script setup lang="ts">
import { ref } from "vue";
import { Eye, EyeOff } from "@lucide/vue";
import { Input } from "@/components/ui/input";

/**
 * Password input with a show/hide toggle. Ported from mdeo-cloud's PasswordField,
 * rebuilt on this app's plain Input (no InputGroup dependency in this project).
 */
defineProps<{
    id?: string;
    placeholder?: string;
    autocomplete?: string;
    disabled?: boolean;
    showToggle?: boolean;
}>();

const model = defineModel<string>();
const show = ref(false);
</script>

<template>
    <div class="relative">
        <Input
            :id="id"
            v-model="model"
            :type="show ? 'text' : 'password'"
            :autocomplete="autocomplete"
            :placeholder="placeholder"
            :disabled="disabled"
            class="pr-10"
        />
        <button
            v-if="showToggle !== false"
            type="button"
            class="absolute inset-y-0 right-0 flex w-10 items-center justify-center text-muted-foreground hover:text-foreground disabled:opacity-50"
            :disabled="disabled"
            :aria-label="show ? 'Hide password' : 'Show password'"
            @click="show = !show"
        >
            <component :is="show ? EyeOff : Eye" class="size-4" />
        </button>
    </div>
</template>
