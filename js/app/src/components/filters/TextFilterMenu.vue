<script setup lang="ts">
import { computed } from "vue";
import { Input } from "@/components/ui/input";

/**
 * Free-text menu for the customer filter. `/api/filters` does not enumerate
 * customers (decided 2026-07-15), so instead of a multi-select list the menu is
 * a single text field mapped to the `customer` search param.
 */
const props = defineProps<{ modelValue: string; placeholder?: string }>();

const emit = defineEmits<{ "update:modelValue": [value: string] }>();

const value = computed({
    get: () => props.modelValue,
    set: (v: string | number) => emit("update:modelValue", String(v)),
});
</script>

<template>
    <div class="p-3">
        <Input
            v-model="value"
            type="text"
            :placeholder="placeholder"
            class="h-8"
            autocomplete="off"
        />
    </div>
</template>
