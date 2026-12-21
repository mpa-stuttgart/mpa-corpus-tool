// The primitives are the pipeline editor's; the app draws with the same copy.
// The files kept here are the app's own: an overlay whose motion role
// motion.test.ts reads from this folder, or one that differs from the editor's.
export {
    Dialog, DialogClose, DialogDescription, DialogHeader, DialogTitle, DialogTrigger,
} from "@mpa/corpus-pipeline-editor/ui/dialog"
export { default as DialogContent } from "./DialogContent.vue"
export { default as DialogFooter } from "./DialogFooter.vue"
export { default as DialogOverlay } from "./DialogOverlay.vue"
export { default as DialogScrollContent } from "./DialogScrollContent.vue"
