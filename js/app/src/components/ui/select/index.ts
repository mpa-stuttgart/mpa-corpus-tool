// The primitives are the pipeline editor's; the app draws with the same copy.
// The files kept here are the app's own: an overlay whose motion role
// motion.test.ts reads from this folder, or one that differs from the editor's.
export {
    Select, SelectGroup, SelectItem, SelectItemText, SelectLabel, SelectScrollDownButton,
    SelectScrollUpButton, SelectSeparator, SelectTrigger, SelectValue,
} from "@mpa/corpus-pipeline-editor/ui/select"
export { default as SelectContent } from "./SelectContent.vue"
