import { ref } from "vue";

/**
 * Height in px of what hangs over the bottom of the agent conversation (the
 * research caption, AgentProgressHint). The timeline keeps that much room
 * under its last line, so the line being read is never under the caption.
 * One agent conversation exists at a time (useAgent is a singleton), so one
 * value is enough.
 */
export const chatOverlayHeight = ref(0);
