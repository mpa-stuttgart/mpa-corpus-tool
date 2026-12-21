// The primitives are the pipeline editor's; the app draws with the same copy.
// The files kept here are the app's own: an overlay whose motion role
// motion.test.ts reads from this folder, or one that differs from the editor's.
export { Popover, PopoverTrigger } from "@mpa/corpus-pipeline-editor/ui/popover"
export { default as PopoverAnchor } from "./PopoverAnchor.vue"
export { default as PopoverContent } from "./PopoverContent.vue"
