import { onUnmounted, readonly, ref } from "vue";
import { useI18n } from "vue-i18n";
import {
    canRecord,
    pcm16ToWav,
    Pcm16Streamer,
    SAMPLE_RATE,
} from "@/lib/audio";

/**
 * Dictation for a composer: keep the microphone open and get words while the
 * person is still speaking.
 *
 * The browser taps 16-kHz mono PCM, cuts it preferably at a short pause and
 * posts independent WAV slices to `/api/transcribe`. The calls are strictly
 * serial: a slow recognizer builds a small in-memory queue instead of sending
 * overlapping work. Nothing leaves the MPA and nothing is stored.
 *
 * Every settled slice is APPENDED to whatever is in the box. This lets words
 * appear during the recording without provisional text being duplicated or a
 * correction overwriting something typed at the same time.
 *
 * Availability is module-level and fetched once (`/api/speech`) — several
 * composers ask, one answer. The recording state is per call while ownership
 * is shared, so only one field can listen at a time.
 */

/** Whether this deploy has a transcription service. `null` = not asked yet, so
 *  the button can stay hidden instead of flickering in when the answer is no. */
const available = ref<boolean | null>(null);
let inFlight: Promise<void> | null = null;
let stopActiveRecording: (() => void) | null = null;
let activeOwner: symbol | null = null;

export function loadSpeechAvailability(): Promise<void> {
    if (available.value !== null) return Promise.resolve();
    if (inFlight) return inFlight;
    inFlight = (async () => {
        try {
            const res = await fetch("/api/speech");
            if (!res.ok) {
                available.value = res.status === 404 ? false : null;
                return;
            }
            available.value = !!(await res.json())?.available;
        } catch {
            // A temporary network failure must not hide dictation for the rest
            // of the session. The next composer that mounts retries the check.
            available.value = null;
        } finally {
            inFlight = null;
        }
    })();
    return inFlight;
}

/** Offered when the deploy has a service AND this browser can record. */
export const speechOffered = readonly(available);

/** Join recognized words to a partially written text without changing what
 *  was already there. Shared by every prose field so spacing cannot drift. */
export function appendDictation(current: string, recognized: string): string {
    const text = recognized.trim();
    if (!text) return current;
    return current.trim() ? `${current.trimEnd()} ${text}` : text;
}

/** A forgotten microphone must not record the room for an afternoon. */
const MAX_MS = 5 * 60 * 1000;

/** A natural pause after this much speech publishes the next words. */
const MIN_SLICE_SAMPLES = Math.round(SAMPLE_RATE * 2.25);
/** Continuous speech is still shown regularly; a quiet seam is preferred. */
const MAX_SLICE_SAMPLES = SAMPLE_RATE * 4;
const FINAL_MIN_SAMPLES = Math.round(SAMPLE_RATE * 0.35);
const SILENCE_SAMPLES = Math.round(SAMPLE_RATE * 0.55);
const LEVEL_WINDOW = Math.round(SAMPLE_RATE * 0.2);
const QUIET_SEARCH = SAMPLE_RATE * 2;
const CONTEXT_CHARS = 200;
const RETRYABLE_STATUS = new Set([408, 425, 429, 502, 503, 504]);
type TranscriptionOutcome = "ok" | "retry" | "failed";

/** PCM blocks into one continuous block, preserving their order. */
export function joinPcm(parts: readonly Int16Array[]): Int16Array {
    const length = parts.reduce((sum, part) => sum + part.length, 0);
    const merged = new Int16Array(length);
    let offset = 0;
    for (const part of parts) {
        merged.set(part, offset);
        offset += part.length;
    }
    return merged;
}

/** Normalized signal level (0..1), used only to find speech pauses. */
export function pcmRms(samples: Int16Array): number {
    if (!samples.length) return 0;
    let sum = 0;
    for (let i = 0; i < samples.length; i++) {
        const value = samples[i] / 32768;
        sum += value * value;
    }
    return Math.sqrt(sum / samples.length);
}

/**
 * Prefer the quietest 200-ms seam near the back of a full slice. The samples
 * after it remain queued, so a word is not discarded merely because the
 * four-second display budget ended.
 */
export function quietCut(samples: Int16Array, noiseFloor = 0.004): number {
    if (samples.length <= MIN_SLICE_SAMPLES) return samples.length;
    const start = Math.max(MIN_SLICE_SAMPLES,
        samples.length - QUIET_SEARCH);
    const threshold = Math.max(0.012, noiseFloor * 2);
    let best = samples.length;
    let bestLevel = Number.POSITIVE_INFINITY;
    for (let at = start; at + LEVEL_WINDOW <= samples.length; at += LEVEL_WINDOW) {
        const level = pcmRms(samples.subarray(at, at + LEVEL_WINDOW));
        if (level < bestLevel) {
            bestLevel = level;
            best = at + LEVEL_WINDOW;
        }
    }
    return bestLevel < threshold ? best : samples.length;
}

export function useSpeechInput(onText: (text: string) => void) {
    const { t, locale } = useI18n();

    const recording = ref(false);
    const busy = ref(false);
    const error = ref<string | null>(null);

    let stream: MediaStream | null = null;
    let streamer: Pcm16Streamer | null = null;
    let pcmParts: Int16Array[] = [];
    let pcmSamples = 0;
    let speechSeen = false;
    let quietSamples = 0;
    let noiseFloor = 0.004;
    let calibrationSamples = 0;
    let calibrationLevel = 0;
    let generation = 0;
    let recognized = "";
    let transcriptionFailed = false;
    let finalizing = false;
    let queue: Array<{ generation: number; wav: Blob }> = [];
    let draining: Promise<void> | null = null;
    let stopTimer: ReturnType<typeof setTimeout> | null = null;
    let errorTimer: ReturnType<typeof setTimeout> | null = null;
    let transcribeAbort: AbortController | null = null;
    let disposed = false;
    const owner = Symbol("dictation");

    function fail(message: string) {
        if (disposed) return;
        error.value = message;
        if (errorTimer) clearTimeout(errorTimer);
        errorTimer = setTimeout(() => { error.value = null; }, 6000);
    }

    /** Hand the microphone back to the operating system. Without this the
     *  browser keeps showing its recording indicator after a dictation. */
    function release() {
        const activeStreamer = streamer;
        streamer = null;
        void activeStreamer?.close();
        stream?.getTracks().forEach((track) => track.stop());
        stream = null;
        if (activeOwner === owner) {
            activeOwner = null;
            stopActiveRecording = null;
        }
        if (stopTimer) {
            clearTimeout(stopTimer);
            stopTimer = null;
        }
    }

    async function transcribe(
        wav: Blob,
        itemGeneration: number,
        reportError: boolean,
    ): Promise<TranscriptionOutcome> {
        const controller = new AbortController();
        transcribeAbort = controller;
        try {
            const form = new FormData();
            form.append("file", wav, "diktat.wav");
            const context = recognized.slice(-CONTEXT_CHARS);
            if (context) form.append("context", context);
            const res = await fetch(
                `/api/transcribe?lang=${locale.value}&partial=1`, {
                method: "POST",
                credentials: "include",
                body: form,
                signal: controller.signal,
            });
            const data = await res.json().catch(() => ({}));
            if (!res.ok) {
                // A quiet slice is a normal live-recording event. The backend
                // currently returns an empty 200 for partials, but treating a
                // 422 from an older backend the same keeps rolling deploys calm.
                if (res.status === 422) return "ok";
                const message = data?.detail || t("agent.speech.failed");
                if (!(res.status >= 500 || RETRYABLE_STATUS.has(res.status))) {
                    transcriptionFailed = true;
                    fail(message);
                    return "failed";
                }
                throw new Error(message);
            }
            const text = String(data?.text ?? "").trim();
            if (text && !disposed && generation === itemGeneration) {
                onText(text);
                recognized = appendDictation(recognized, text);
            }
            return "ok";
        } catch (exc) {
            if (reportError && !controller.signal.aborted && !disposed
                && generation === itemGeneration) {
                transcriptionFailed = true;
                fail(exc instanceof Error && exc.message
                    ? exc.message
                    : t("agent.speech.failed"));
            }
            return "retry";
        } finally {
            if (transcribeAbort === controller) transcribeAbort = null;
        }
    }

    async function drain() {
        while (queue.length && !disposed) {
            const item = queue.shift()!;
            if (item.generation !== generation) continue;
            // One retry covers a short service wake-up without sending two
            // requests concurrently or losing a spoken slice immediately.
            const outcome = await transcribe(item.wav, item.generation, false);
            if (outcome === "retry" && !disposed
                && item.generation === generation) {
                await transcribe(item.wav, item.generation, true);
            }
        }
    }

    function ensureDrain(): Promise<void> {
        if (!draining) {
            draining = drain().finally(() => { draining = null; });
        }
        return draining;
    }

    function enqueue(samples: Int16Array, final = false) {
        if (samples.length < FINAL_MIN_SAMPLES) {
            if (!final || !samples.length) return;
            // A very short last word is still speech. Padding it with silence
            // reaches the recognizer's safe minimum without inventing audio.
            const padded = new Int16Array(FINAL_MIN_SAMPLES);
            padded.set(samples);
            samples = padded;
        }
        queue.push({ generation, wav: pcm16ToWav(samples) });
        void ensureDrain();
    }

    function resetVoiceState() {
        speechSeen = false;
        quietSamples = 0;
    }

    function observeLevel(samples: Int16Array) {
        const level = pcmRms(samples);
        // The opening 400 ms establish the room's noise floor. It is capped so
        // somebody who starts speaking immediately cannot calibrate their own
        // voice away.
        if (calibrationSamples < SAMPLE_RATE * 0.4) {
            calibrationLevel += level * samples.length;
            calibrationSamples += samples.length;
            noiseFloor = Math.max(0.001, Math.min(0.012,
                calibrationLevel / Math.max(1, calibrationSamples)));
        }
        const speechThreshold = Math.max(0.018, noiseFloor * 2.8);
        const quietThreshold = Math.max(0.010, noiseFloor * 1.8);
        if (level >= speechThreshold) {
            speechSeen = true;
            quietSamples = 0;
        } else if (speechSeen && level < quietThreshold) {
            quietSamples += samples.length;
        } else if (speechSeen) {
            quietSamples = 0;
        }
    }

    function rebuildVoiceState(samples: Int16Array) {
        resetVoiceState();
        for (let at = 0; at < samples.length; at += LEVEL_WINDOW) {
            observeLevel(samples.subarray(at,
                Math.min(samples.length, at + LEVEL_WINDOW)));
        }
    }

    function flushSlice(atPause: boolean, final = false) {
        if (!pcmSamples) return;
        const all = joinPcm(pcmParts);
        let cut = all.length;
        if (!atPause && !final && all.length >= MAX_SLICE_SAMPLES) {
            cut = quietCut(all, noiseFloor);
        }
        const spoken = all.subarray(0, cut);
        const remainder = all.subarray(cut);
        // Level detection chooses a pleasant word boundary, never whether
        // speech is kept. Only mathematical near-silence is skipped here; the
        // backend remains the authority for room tone and faint speech.
        if (final || pcmRms(spoken) >= 0.001) enqueue(spoken, final);
        pcmParts = remainder.length ? [new Int16Array(remainder)] : [];
        pcmSamples = remainder.length;
        rebuildVoiceState(remainder);
    }

    function receivePcm(samples: Int16Array, itemGeneration: number) {
        if (disposed || (!recording.value && !finalizing)
            || itemGeneration !== generation) return;
        pcmParts.push(samples);
        pcmSamples += samples.length;
        observeLevel(samples);
        if (pcmSamples >= MIN_SLICE_SAMPLES
            && speechSeen && quietSamples >= SILENCE_SAMPLES) {
            flushSlice(true);
        } else if (pcmSamples >= MAX_SLICE_SAMPLES) {
            flushSlice(false);
        }
    }

    /** This field gives up the microphone, where it held it. */
    function releaseOwnership() {
        if (activeOwner === owner) {
            activeOwner = null;
            stopActiveRecording = null;
        }
    }

    /** Start the audio clock in this direct click turn, or null after saying
     *  why not. If microphone permission opens a dialog, some browsers no
     *  longer consider its later continuation a user gesture. */
    async function prepareAudio(): Promise<AudioContext | null> {
        try {
            return await Pcm16Streamer.prepareContext();
        } catch {
            releaseOwnership();
            busy.value = false;
            if (!disposed) fail(t("agent.speech.failed"));
            return null;
        }
    }

    /** The microphone's stream, or null after saying why not. */
    async function openMicrophone(preparedContext: AudioContext): Promise<MediaStream | null> {
        try {
            // The permission prompt is part of the active operation: while it
            // is open, the question cannot be sent and a second tap is ignored.
            // Dictation in an office: one channel, and the three cleanups a
            // laptop microphone needs to be transcribable at all.
            return await navigator.mediaDevices.getUserMedia({
                audio: {
                    channelCount: 1,
                    echoCancellation: true,
                    noiseSuppression: true,
                    autoGainControl: true,
                },
            });
        } catch {
            void preparedContext?.close().catch(() => undefined);
            releaseOwnership();
            busy.value = false;
            // Denied, or no microphone attached — one message either way,
            // because the fix is the same place in the browser.
            if (!disposed) fail(t("agent.speech.denied"));
            return null;
        }
    }

    /** A fresh recording's state: nothing heard, nothing recognized. */
    function resetRecording() {
        pcmParts = [];
        pcmSamples = 0;
        calibrationSamples = 0;
        calibrationLevel = 0;
        noiseFloor = 0.004;
        recognized = "";
        transcriptionFailed = false;
        finalizing = false;
        queue = [];
        resetVoiceState();
    }

    /** Record from `opened`: the streamer feeds the transcription. */
    async function beginRecording(opened: MediaStream, prepared: AudioContext) {
        let preparedContext: AudioContext | null = prepared;
        try {
            generation++;
            const itemGeneration = generation;
            stream = opened;
            resetRecording();
            streamer = await Pcm16Streamer.create(
                opened,
                (pcm) => receivePcm(pcm, itemGeneration),
                preparedContext,
            );
            preparedContext = null;
            if (disposed || activeOwner !== owner) {
                release();
                busy.value = false;
                return;
            }
            busy.value = false;
            recording.value = true;
            stopTimer = setTimeout(() => stop(), MAX_MS);
        } catch {
            // Pcm16Streamer owns and closes the prepared context once create()
            // starts. A failure before that point still arrives here safely.
            void preparedContext?.close().catch(() => undefined);
            preparedContext = null;
            opened.getTracks().forEach((track) => track.stop());
            stream = null;
            streamer = null;
            pcmParts = [];
            pcmSamples = 0;
            releaseOwnership();
            busy.value = false;
            if (!disposed) fail(t("agent.speech.failed"));
        }
    }

    async function start() {
        if (disposed || recording.value || busy.value) return;
        if (!canRecord()) {
            fail(t("agent.speech.unsupported"));
            return;
        }
        // Only one field may listen at a time. Moving to another microphone
        // finishes the previous sentence before opening the new stream.
        if (activeOwner !== owner) stopActiveRecording?.();
        activeOwner = owner;
        stopActiveRecording = stop;
        busy.value = true;
        const preparedContext = await prepareAudio();
        if (!preparedContext) return;
        const opened = await openMicrophone(preparedContext);
        if (!opened) return;
        // A second field may have claimed dictation while the browser's
        // permission prompt was open. Its stream wins; discard this one.
        if (disposed || activeOwner !== owner) {
            opened.getTracks().forEach((track) => track.stop());
            void preparedContext.close().catch(() => undefined);
            busy.value = false;
            return;
        }
        await beginRecording(opened, preparedContext);
    }

    function stop() {
        if (!recording.value) return;
        recording.value = false;
        busy.value = true;
        finalizing = true;
        const stoppedGeneration = generation;
        void (async () => {
            // The worklet owns a very short page of samples. Ask for it before
            // encoding the final WAV so the end of the last word is retained.
            await streamer?.flush().catch(() => undefined);
            if (disposed || generation !== stoppedGeneration) return;
            flushSlice(false, true);
            finalizing = false;
            release();
            await ensureDrain();
            // A slice can be enqueued while the drain's finally callback is
            // settling; loop until both the queue and the active drain agree.
            while (queue.length && !disposed
                && generation === stoppedGeneration) {
                await ensureDrain();
            }
            if (!disposed && generation === stoppedGeneration) {
                if (!recognized.trim() && !transcriptionFailed) {
                    fail(t("agent.speech.silent"));
                }
                busy.value = false;
            }
        })().finally(() => {
            if (generation === stoppedGeneration) finalizing = false;
        });
    }

    function toggle() {
        if (recording.value) stop();
        else void start();
    }

    function discard() {
        disposed = true;
        generation++;
        finalizing = false;
        pcmParts = [];
        pcmSamples = 0;
        queue = [];
        recording.value = false;
        busy.value = false;
        transcribeAbort?.abort();
        transcribeAbort = null;
        if (errorTimer) {
            clearTimeout(errorTimer);
            errorTimer = null;
        }
        release();
    }

    // Leaving the page mid-recording must not leave the microphone open.
    onUnmounted(discard);

    return { recording, busy, error, start, stop, toggle, discard };
}
