/**
 * Recorded audio into what a speech model wants: 16-kHz mono PCM WAV.
 *
 * The conversion happens HERE, in the browser, and not on the server — every
 * engine (whisper.cpp, faster-whisper, a vLLM ASR service) wants 16 kHz mono
 * anyway, the Web Audio API resamples for free, and doing it here is what keeps
 * ffmpeg out of the backend image. What the browser hands us from a
 * MediaRecorder is Opus in a WebM container at 48 kHz, which none of them read.
 */

/** What every speech model of this generation is trained on. */
export const SAMPLE_RATE = 16000;

/** 16-kHz mono PCM as a WAV file, without another decode/resample pass. */
export function pcm16ToWav(samples: Int16Array): Blob {
    const bytes = new ArrayBuffer(44 + samples.length * 2);
    const view = new DataView(bytes);
    const text = (at: number, value: string) => {
        for (let i = 0; i < value.length; i++) {
            view.setUint8(at + i, value.charCodeAt(i));
        }
    };
    text(0, "RIFF");
    view.setUint32(4, 36 + samples.length * 2, true);
    text(8, "WAVE");
    text(12, "fmt ");
    view.setUint32(16, 16, true);
    view.setUint16(20, 1, true);
    view.setUint16(22, 1, true);
    view.setUint32(24, SAMPLE_RATE, true);
    view.setUint32(28, SAMPLE_RATE * 2, true);
    view.setUint16(32, 2, true);
    view.setUint16(34, 16, true);
    text(36, "data");
    view.setUint32(40, samples.length * 2, true);
    for (let i = 0; i < samples.length; i++) {
        view.setInt16(44 + i * 2, samples[i], true);
    }
    return new Blob([bytes], { type: "audio/wav" });
}

/** RIFF/WAVE header plus 16-bit little-endian samples. */
function encodeWav(samples: Float32Array, rate: number): Blob {
    const bytes = new ArrayBuffer(44 + samples.length * 2);
    const view = new DataView(bytes);
    const text = (at: number, s: string) => {
        for (let i = 0; i < s.length; i++) view.setUint8(at + i, s.charCodeAt(i));
    };
    text(0, "RIFF");
    view.setUint32(4, 36 + samples.length * 2, true);
    text(8, "WAVE");
    text(12, "fmt ");
    view.setUint32(16, 16, true);          // PCM header length
    view.setUint16(20, 1, true);           // format: uncompressed PCM
    view.setUint16(22, 1, true);           // channels: mono
    view.setUint32(24, rate, true);
    view.setUint32(28, rate * 2, true);    // byte rate
    view.setUint16(32, 2, true);           // block align
    view.setUint16(34, 16, true);          // bits per sample
    text(36, "data");
    view.setUint32(40, samples.length * 2, true);
    for (let i = 0; i < samples.length; i++) {
        // Clamp before scaling: a sample above 1.0 would wrap around and turn
        // a loud passage into a burst of noise.
        const s = Math.max(-1, Math.min(1, samples[i]));
        view.setInt16(44 + i * 2, s < 0 ? s * 0x8000 : s * 0x7fff, true);
    }
    return new Blob([bytes], { type: "audio/wav" });
}

/**
 * Decode whatever was recorded, mix it to one channel at {@link SAMPLE_RATE}
 * and return it as a WAV blob. Throws when the browser cannot decode the
 * recording — the caller reports that as a failed dictation rather than
 * uploading bytes no engine will read.
 */
export async function toWav16k(recorded: Blob): Promise<Blob> {
    const bytes = await recorded.arrayBuffer();
    // A plain AudioContext for decoding (OfflineAudioContext would decode at
    // its own rate); closed right after, so a dictation does not leave an
    // audio graph running.
    const decoder = new AudioContext();
    let decoded: AudioBuffer;
    try {
        decoded = await decoder.decodeAudioData(bytes);
    } finally {
        void decoder.close();
    }
    const frames = Math.max(1, Math.ceil(decoded.duration * SAMPLE_RATE));
    // One output channel: connecting a stereo source to a mono destination
    // down-mixes it, which is what we want — a laptop microphone's two
    // channels are the same voice twice.
    const offline = new OfflineAudioContext(1, frames, SAMPLE_RATE);
    const source = offline.createBufferSource();
    source.buffer = decoded;
    source.connect(offline.destination);
    source.start();
    const rendered = await offline.startRendering();
    return encodeWav(rendered.getChannelData(0), SAMPLE_RATE);
}

// The audio rendering thread forwards small float blocks to the page. Loading
// it from a Blob URL keeps the recorder independent of the application's base
// path and build output.
const PCM_TAP_SOURCE = `
class PcmTap extends AudioWorkletProcessor {
  constructor() {
    super();
    this.parts = [];
    this.length = 0;
    this.port.onmessage = (event) => {
      if (event.data !== "flush") return;
      this.emitSamples();
      this.port.postMessage({ type: "flushed" });
    };
  }
  emitSamples() {
    if (!this.length) return;
    const merged = new Float32Array(this.length);
    let offset = 0;
    for (const part of this.parts) {
      merged.set(part, offset);
      offset += part.length;
    }
    this.parts = [];
    this.length = 0;
    this.port.postMessage(
      { type: "samples", samples: merged }, [merged.buffer]);
  }
  process(inputs) {
    const channel = inputs[0] && inputs[0][0];
    if (channel && channel.length) {
      this.parts.push(new Float32Array(channel));
      this.length += channel.length;
      if (this.length >= 1024) this.emitSamples();
    }
    return true;
  }
}
registerProcessor("pcm-tap", PcmTap);
`;

function createRecordingContext(): AudioContext {
    // Asking the graph for the target rate lets the browser perform its
    // band-limited hardware resampling. A few older browsers reject the rate;
    // the continuous resampler below remains their fallback.
    try {
        return new AudioContext({
            sampleRate: SAMPLE_RATE,
            latencyHint: "interactive",
        });
    } catch {
        return new AudioContext({ latencyHint: "interactive" });
    }
}

function within(
    operation: Promise<unknown>,
    milliseconds: number,
    message: string,
): Promise<void> {
    return new Promise((resolve, reject) => {
        const timer = setTimeout(() => reject(new Error(message)), milliseconds);
        operation.then(() => {
            clearTimeout(timer);
            resolve();
        }, (error) => {
            clearTimeout(timer);
            reject(error);
        });
    });
}

/**
 * Continuously tap a microphone stream as 16-kHz mono PCM.
 *
 * AudioWorklet keeps collecting while the main thread is briefly busy. Older
 * browsers fall back to ScriptProcessorNode. Downsampling keeps its fractional
 * position between blocks, so no sample is repeated or lost at a boundary.
 */
export class Pcm16Streamer {
    private readonly context: AudioContext;
    private readonly source: MediaStreamAudioSourceNode;
    private readonly silent: GainNode;
    private readonly onChunk: (pcm: Int16Array) => void;
    private processor: ScriptProcessorNode | null = null;
    private worklet: AudioWorkletNode | null = null;
    private readonly ratio: number;
    private position = 0;
    private tail = new Float32Array(0);
    private closed = false;
    private finishFlush: (() => void) | null = null;

    private constructor(
        stream: MediaStream,
        onChunk: (pcm: Int16Array) => void,
        context?: AudioContext,
    ) {
        this.onChunk = onChunk;
        this.context = context ?? createRecordingContext();
        this.ratio = this.context.sampleRate / SAMPLE_RATE;
        this.source = this.context.createMediaStreamSource(stream);
        // A zero-gain connection makes browsers render the graph without
        // feeding the microphone back through the speakers.
        this.silent = this.context.createGain();
        this.silent.gain.value = 0;
    }

    static async create(
        stream: MediaStream,
        onChunk: (pcm: Int16Array) => void,
        context?: AudioContext,
    ): Promise<Pcm16Streamer> {
        const result = new Pcm16Streamer(stream, onChunk, context);
        try {
            await result.initialize();
            return result;
        } catch (error) {
            await result.close();
            throw error;
        }
    }

    /** Start the audio clock in the microphone button's direct click turn. */
    static async prepareContext(): Promise<AudioContext> {
        const context = createRecordingContext();
        try {
            if (context.state === "suspended") {
                await within(context.resume(), 1500,
                    "recording context did not start");
            }
            if (context.state !== "running") {
                throw new Error("recording context did not start");
            }
            return context;
        } catch (error) {
            await context.close().catch(() => undefined);
            throw error;
        }
    }

    private async initialize() {
        try {
            if (!this.context.audioWorklet) throw new Error("no AudioWorklet");
            const url = URL.createObjectURL(new Blob(
                [PCM_TAP_SOURCE], { type: "application/javascript" }));
            try {
                await this.context.audioWorklet.addModule(url);
            } finally {
                URL.revokeObjectURL(url);
            }
            this.worklet = new AudioWorkletNode(this.context, "pcm-tap");
            this.worklet.port.onmessage = (event: MessageEvent<{
                type: "samples"; samples: Float32Array;
            } | { type: "flushed" }>) => {
                if (event.data.type === "samples") {
                    this.process(event.data.samples);
                } else {
                    this.finishFlush?.();
                }
            };
            this.source.connect(this.worklet);
            this.worklet.connect(this.silent);
        } catch {
            this.worklet?.disconnect();
            if (this.worklet) this.worklet.port.onmessage = null;
            this.worklet = null;
            this.source.disconnect();
            // A short fallback buffer limits the unsent tail on browsers
            // without AudioWorklet to roughly 11–32 ms.
            this.processor = this.context.createScriptProcessor(512, 1, 1);
            this.processor.onaudioprocess = (event) => {
                this.process(event.inputBuffer.getChannelData(0));
            };
            this.source.connect(this.processor);
            this.processor.connect(this.silent);
        }
        this.silent.connect(this.context.destination);
        if (this.context.state === "suspended") {
            await within(this.context.resume(), 1500,
                "recording context did not start");
        }
        if (this.context.state !== "running") {
            throw new Error("recording context did not start");
        }
    }

    private process(input: Float32Array) {
        if (this.closed) return;
        const combined = new Float32Array(this.tail.length + input.length);
        combined.set(this.tail);
        combined.set(input, this.tail.length);

        const output: number[] = [];
        let cursor = this.position;
        while (cursor + 1 < combined.length) {
            const index = Math.floor(cursor);
            const fraction = cursor - index;
            output.push(combined[index] * (1 - fraction)
                + combined[index + 1] * fraction);
            cursor += this.ratio;
        }
        const consumed = Math.min(Math.floor(cursor), combined.length);
        this.tail = combined.slice(consumed);
        this.position = cursor - consumed;

        if (!output.length) return;
        const pcm = new Int16Array(output.length);
        for (let i = 0; i < output.length; i++) {
            const sample = Math.max(-1, Math.min(1, output[i]));
            pcm[i] = sample < 0 ? sample * 0x8000 : sample * 0x7fff;
        }
        this.onChunk(pcm);
    }

    /** Deliver the worklet's short pending tail before a recording is closed. */
    async flush() {
        if (this.closed) return;
        if (!this.worklet) {
            // ScriptProcessor has no private page-side buffer. Suspending waits
            // for the callback currently in flight; its configured tail is at
            // most 512 source frames.
            await within(this.context.suspend(), 300,
                "recording context did not stop").catch(() => undefined);
            return;
        }
        await new Promise<void>((resolve) => {
            const timeout = setTimeout(() => {
                if (this.finishFlush === finish) finish();
            }, 300);
            const finish = () => {
                clearTimeout(timeout);
                if (this.finishFlush === finish) this.finishFlush = null;
                resolve();
            };
            this.finishFlush = finish;
            this.worklet?.port.postMessage("flush");
        });
    }

    async close() {
        if (this.closed) return;
        this.closed = true;
        this.finishFlush?.();
        this.finishFlush = null;
        if (this.processor) this.processor.onaudioprocess = null;
        if (this.worklet) {
            this.worklet.port.onmessage = null;
            this.worklet.port.close();
        }
        try {
            this.source.disconnect();
            this.processor?.disconnect();
            this.worklet?.disconnect();
            this.silent.disconnect();
        } catch {
            // The browser may already have disconnected a stopped track.
        }
        await this.context.close().catch(() => undefined);
    }
}

/** Whether this browser can record at all — the microphone button does not
 *  show where it cannot (an old browser, or a page served over plain http,
 *  where `mediaDevices` is simply absent). */
export function canRecord(): boolean {
    return typeof navigator !== "undefined"
        && !!navigator.mediaDevices?.getUserMedia
        && typeof AudioContext !== "undefined";
}
