<script setup lang="ts">
import { computed, ref } from "vue";
import { useI18n } from "vue-i18n";
import { Filter, Plus, Search, SlidersHorizontal, Star, Trash2 } from "@lucide/vue";
import SgSpecimen from "../SgSpecimen.vue";
import { Badge } from "@/components/ui/badge";
import { Button, TooltipButton } from "@/components/ui/button";
import { Checkbox } from "@/components/ui/checkbox";
import {
    Dialog,
    DialogContent,
    DialogDescription,
    DialogFooter,
    DialogHeader,
    DialogTitle,
    DialogTrigger,
} from "@/components/ui/dialog";
import { Input } from "@/components/ui/input";
import { Label } from "@/components/ui/label";
import { RadioGroup, RadioGroupItem } from "@/components/ui/radio-group";
import {
    NumberField,
    NumberFieldContent,
    NumberFieldDecrement,
    NumberFieldIncrement,
    NumberFieldInput,
} from "@/components/ui/number-field";
import { Popover, PopoverContent, PopoverTrigger } from "@/components/ui/popover";
import {
    Select,
    SelectContent,
    SelectGroup,
    SelectItem,
    SelectLabel,
    SelectTrigger,
    SelectValue,
} from "@/components/ui/select";
import { Separator } from "@/components/ui/separator";
import { Skeleton } from "@/components/ui/skeleton";
import { Switch } from "@/components/ui/switch";
import { Textarea } from "@/components/ui/textarea";
import { Tabs, TabsContent, TabsList, TabsTrigger } from "@/components/ui/tabs";
import { Toggle } from "@/components/ui/toggle";
import { ToggleGroup, ToggleGroupItem } from "@/components/ui/toggle-group";
import { TooltipHint } from "@/components/ui/tooltip";

/**
 * The primitives, live. Not screenshots and not re-implementations: these are
 * the same components the app imports, so a change to a variant shows up here
 * on the next reload without anyone maintaining this page.
 */

const BUTTON_VARIANTS = ["default", "secondary", "outline", "ghost", "link", "destructive"] as const;
const BUTTON_SIZES = ["xs", "sm", "default", "lg"] as const;
const ICON_SIZES = ["icon-xs", "icon-sm", "icon", "icon-lg"] as const;
const BADGE_VARIANTS = ["default", "secondary", "outline", "destructive"] as const;

const { t } = useI18n();

const checked = ref(true);
const switched = ref(true);
const toggled = ref(false);
const view = ref("liste");
// Markup quoted in a note, kept out of the message: vue-i18n warns about HTML
// inside one.
const NATIVE_RADIO = '<input type="radio">';

// Stable option values; only the labels follow the language.
const GRADES = computed(() => [
    { value: "report", label: t("styleguide.controls.choices.report") },
    { value: "expertOpinion", label: t("styleguide.controls.choices.expertOpinion") },
]);
const grade = ref("report");
const method = ref("");
const amount = ref(12);
const tab = ref("belege");
const dialogOpen = ref(false);
</script>

<template>
    <SgSpecimen
        :title="t('styleguide.controls.buttonVariants.title')"
        :note="t('styleguide.controls.buttonVariants.note')"
        code='<Button variant="…">'
    >
        <Button v-for="v in BUTTON_VARIANTS" :key="v" :variant="v">{{ v }}</Button>
        <Button disabled>disabled</Button>
    </SgSpecimen>

    <SgSpecimen
        :title="t('styleguide.controls.buttonSizes.title')"
        :note="t('styleguide.controls.buttonSizes.note')"
        code='<Button size="…">'
    >
        <Button v-for="s in BUTTON_SIZES" :key="s" :size="s" variant="outline">
            <Plus />
            {{ s }}
        </Button>
    </SgSpecimen>

    <SgSpecimen
        :title="t('styleguide.controls.iconButton.title')"
        :note="t('styleguide.controls.iconButton.note')"
        code='<TooltipButton tooltip="…" size="icon-sm">'
    >
        <!-- outline rather than ghost here: the four sizes differ in the box,
             not in the glyph, and a ghost button has no box until you hover. -->
        <TooltipButton
            v-for="s in ICON_SIZES"
            :key="s"
            :size="s"
            variant="outline"
            :tooltip="`size=&quot;${s}&quot;`"
        >
            <Search />
        </TooltipButton>
        <TooltipButton
            variant="ghost"
            size="icon-sm"
            :tooltip="t('styleguide.controls.iconButton.delete')"
        >
            <Trash2 class="text-destructive" />
        </TooltipButton>
    </SgSpecimen>

    <SgSpecimen
        :title="t('styleguide.controls.badge.title')"
        :note="t('styleguide.controls.badge.note')"
        code='<Badge variant="…">'
    >
        <Badge v-for="v in BADGE_VARIANTS" :key="v" :variant="v">{{ v }}</Badge>
        <Badge variant="secondary">
            <Star />{{ t("styleguide.controls.badge.withIcon") }}
        </Badge>
    </SgSpecimen>

    <SgSpecimen
        :title="t('styleguide.controls.toggles.title')"
        :note="t('styleguide.controls.toggles.note')"
        code="<Toggle> · <ToggleGroup type=&quot;single&quot;>"
    >
        <Toggle
            v-model="toggled"
            variant="outline"
            :aria-label="t('styleguide.controls.toggles.favoritesOnly')"
        >
            <Star />
            {{ t("styleguide.controls.toggles.favorites") }}
        </Toggle>
        <ToggleGroup v-model="view" type="single" variant="outline">
            <ToggleGroupItem value="liste">{{ t("styleguide.controls.toggles.list") }}</ToggleGroupItem>
            <ToggleGroupItem value="raster">{{ t("styleguide.controls.toggles.grid") }}</ToggleGroupItem>
            <ToggleGroupItem value="tabelle">
                {{ t("styleguide.controls.toggles.table") }}
            </ToggleGroupItem>
        </ToggleGroup>
    </SgSpecimen>

    <SgSpecimen
        :title="t('styleguide.controls.choices.title')"
        :note="t('styleguide.controls.choices.note', { input: NATIVE_RADIO })"
        code="<Switch> · <Checkbox> · <RadioGroup>"
    >
        <div class="flex items-center gap-2">
            <Switch id="sg-switch" v-model="switched" />
            <Label for="sg-switch">{{ t("styleguide.controls.choices.textLayer") }}</Label>
        </div>
        <Separator orientation="vertical" class="h-6" />
        <div class="flex items-center gap-2">
            <Checkbox id="sg-check" v-model="checked" />
            <Label for="sg-check">{{ t("styleguide.sample.tensileTest") }}</Label>
        </div>
        <Separator orientation="vertical" class="h-6" />
        <RadioGroup v-model="grade" class="gap-1.5">
            <div v-for="option in GRADES" :key="option.value" class="flex items-center gap-2">
                <RadioGroupItem :id="`sg-radio-${option.value}`" :value="option.value" />
                <Label :for="`sg-radio-${option.value}`">{{ option.label }}</Label>
            </div>
        </RadioGroup>
    </SgSpecimen>

    <SgSpecimen
        :title="t('styleguide.controls.inputs.title')"
        :note="t('styleguide.controls.inputs.note')"
        code="<Label> + <Input> · <Textarea> · <NumberField>"
        bare
    >
        <div class="flex flex-wrap items-end gap-4">
            <div class="grid gap-1.5">
                <Label for="sg-input">{{ t("styleguide.controls.inputs.searchTerm") }}</Label>
                <Input
                    id="sg-input"
                    class="w-56"
                    :placeholder="t('styleguide.sample.impactTest')"
                />
            </div>
            <div class="grid gap-1.5">
                <Label>{{ t("styleguide.controls.inputs.pagesPerHit") }}</Label>
                <NumberField v-model="amount" :min="1" :max="50" class="w-36">
                    <NumberFieldContent>
                        <NumberFieldDecrement />
                        <!-- The specimen carries its own names: a <Label> beside
                             a control does not name it, and this page is the
                             reference other surfaces are built from. -->
                        <NumberFieldInput :aria-label="t('styleguide.controls.inputs.pagesPerHit')" />
                        <NumberFieldIncrement />
                    </NumberFieldContent>
                </NumberField>
            </div>
            <div class="grid gap-1.5">
                <Label for="sg-textarea">{{ t("styleguide.controls.inputs.remark") }}</Label>
                <Textarea
                    id="sg-textarea"
                    rows="3"
                    class="w-64"
                    :placeholder="t('styleguide.controls.inputs.remarkPlaceholder')"
                />
            </div>
            <div class="grid gap-1.5">
                <Label>{{ t("styleguide.controls.inputs.method") }}</Label>
                <Select v-model="method">
                    <SelectTrigger class="w-56" :aria-label="t('styleguide.controls.inputs.method')">
                        <SelectValue :placeholder="t('styleguide.controls.inputs.allMethods')" />
                    </SelectTrigger>
                    <SelectContent>
                        <SelectGroup>
                            <SelectLabel>{{ t("styleguide.controls.inputs.mechanical") }}</SelectLabel>
                            <SelectItem value="zug">{{ t("styleguide.sample.tensileTest") }}</SelectItem>
                            <SelectItem value="kerb">{{ t("styleguide.sample.impactTest") }}</SelectItem>
                            <SelectItem value="haerte">
                                {{ t("styleguide.sample.hardnessTest") }}
                            </SelectItem>
                        </SelectGroup>
                    </SelectContent>
                </Select>
            </div>
        </div>
    </SgSpecimen>

    <SgSpecimen
        :title="t('styleguide.controls.tabs.title')"
        :note="t('styleguide.controls.tabs.note')"
        code="<Tabs v-model>"
        bare
    >
        <Tabs v-model="tab" class="w-full max-w-md">
            <TabsList>
                <TabsTrigger value="belege">{{ t("styleguide.controls.tabs.citations") }}</TabsTrigger>
                <TabsTrigger value="abbildungen">{{ t("styleguide.controls.tabs.figures") }}</TabsTrigger>
                <TabsTrigger value="verlauf">{{ t("styleguide.controls.tabs.history") }}</TabsTrigger>
            </TabsList>
            <TabsContent value="belege" class="pt-2 text-xs text-muted-foreground">
                {{ t("styleguide.controls.tabs.citationsBody") }}
            </TabsContent>
            <TabsContent value="abbildungen" class="pt-2 text-xs text-muted-foreground">
                {{ t("styleguide.controls.tabs.figuresBody") }}
            </TabsContent>
            <TabsContent value="verlauf" class="pt-2 text-xs text-muted-foreground">
                {{ t("styleguide.controls.tabs.historyBody") }}
            </TabsContent>
        </Tabs>
    </SgSpecimen>

    <SgSpecimen
        :title="t('styleguide.controls.overlays.title')"
        :note="t('styleguide.controls.overlays.note')"
        code="<Popover> · <Dialog> · <TooltipHint>"
    >
        <Popover>
            <PopoverTrigger as-child>
                <Button variant="outline" size="sm">
                    <Filter />{{ t("styleguide.controls.overlays.filter") }}
                </Button>
            </PopoverTrigger>
            <PopoverContent class="w-64">
                <p class="text-xs font-medium">{{ t("styleguide.controls.overlays.period") }}</p>
                <p class="mt-1 text-xs text-muted-foreground">
                    {{ t("styleguide.controls.overlays.popoverBody") }}
                </p>
            </PopoverContent>
        </Popover>

        <Dialog v-model:open="dialogOpen">
            <DialogTrigger as-child>
                <Button variant="outline" size="sm">
                    <SlidersHorizontal />{{ t("styleguide.controls.overlays.dialog") }}
                </Button>
            </DialogTrigger>
            <DialogContent class="sm:max-w-md">
                <DialogHeader>
                    <DialogTitle>{{ t("styleguide.controls.overlays.dialogTitle") }}</DialogTitle>
                    <DialogDescription>
                        {{ t("styleguide.controls.overlays.dialogDescription") }}
                    </DialogDescription>
                </DialogHeader>
                <DialogFooter>
                    <Button variant="outline" @click="dialogOpen = false">
                        {{ t("actions.cancel") }}
                    </Button>
                    <Button @click="dialogOpen = false">
                        {{ t("styleguide.controls.overlays.apply") }}
                    </Button>
                </DialogFooter>
            </DialogContent>
        </Dialog>

        <TooltipHint :text="t('styleguide.controls.overlays.tooltip')">
            <span class="cursor-default text-xs text-muted-foreground underline decoration-dotted">
                {{ t("styleguide.controls.overlays.truncated") }}
            </span>
        </TooltipHint>
    </SgSpecimen>

    <SgSpecimen
        :title="t('styleguide.controls.separators.title')"
        :note="t('styleguide.controls.separators.note')"
        code="<Separator> · <Skeleton>"
        bare
    >
        <div class="max-w-md">
            <div class="flex items-center gap-3 text-xs">
                <span>{{ t("styleguide.controls.separators.left") }}</span>
                <Separator orientation="vertical" class="h-4" />
                <span>{{ t("styleguide.controls.separators.middle") }}</span>
                <Separator orientation="vertical" class="h-4" />
                <span>{{ t("styleguide.controls.separators.right") }}</span>
            </div>
            <Separator class="my-3" />
            <div class="flex flex-col gap-2">
                <Skeleton class="h-4 w-2/3" />
                <Skeleton class="h-3 w-1/3" />
                <Skeleton class="h-3 w-1/2" />
            </div>
        </div>
    </SgSpecimen>
</template>
