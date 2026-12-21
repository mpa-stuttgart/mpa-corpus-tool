import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";

const audioMock = vi.hoisted(() => ({
    canRecord: vi.fn(() => true),
    create: vi.fn(),
    prepareContext: vi.fn(),
    pcm16ToWav: vi.fn((samples: Int16Array) => {
        const bytes = samples.buffer.slice(
            samples.byteOffset, samples.byteOffset + samples.byteLength,
        ) as ArrayBuffer;
        return new Blob([bytes], { type: "audio/wav" });
    }),
}));

vi.mock("vue-i18n", () => ({
    useI18n: () => ({
        t: (key: string) => key,
        locale: { value: "de" },
    }),
}));

vi.mock("@/lib/audio", () => ({
    SAMPLE_RATE: 16000,
    canRecord: audioMock.canRecord,
    pcm16ToWav: audioMock.pcm16ToWav,
    Pcm16Streamer: {
        create: audioMock.create,
        prepareContext: audioMock.prepareContext,
    },
}));

import {
    appendDictation,
    joinPcm,
    pcmRms,
    quietCut,
    useSpeechInput,
} from "./useSpeechInput";

beforeEach(() => {
    audioMock.canRecord.mockReset().mockReturnValue(true);
    audioMock.create.mockReset();
    audioMock.prepareContext.mockReset().mockResolvedValue({
        close: vi.fn(async () => undefined),
    } as unknown as AudioContext);
    audioMock.pcm16ToWav.mockClear();
    vi.spyOn(console, "warn").mockImplementation(() => undefined);
});

afterEach(() => {
    vi.unstubAllGlobals();
    vi.restoreAllMocks();
});

function mediaStream() {
    const stop = vi.fn();
    return {
        value: { getTracks: () => [{ stop }] } as unknown as MediaStream,
        stop,
    };
}

function installStreamers() {
    const callbacks: Array<(samples: Int16Array) => void> = [];
    const closes: Array<ReturnType<typeof vi.fn>> = [];
    const flushes: Array<ReturnType<typeof vi.fn>> = [];
    audioMock.create.mockImplementation(async (
        _stream: MediaStream,
        onChunk: (samples: Int16Array) => void,
    ) => {
        const close = vi.fn(async () => undefined);
        const flush = vi.fn(async () => undefined);
        callbacks.push(onChunk);
        closes.push(close);
        flushes.push(flush);
        return { close, flush };
    });
    return { callbacks, closes, flushes };
}

function loud(seconds = 5) {
    const samples = new Int16Array(16000 * seconds);
    samples.fill(12000);
    return samples;
}

function response(text: string, status = 200) {
    return new Response(JSON.stringify({ text }), {
        status,
        headers: { "content-type": "application/json" },
    });
}

describe("dictation text", () => {
    it("writes into an empty field", () => {
        expect(appendDictation("", "  Kerbschlagbiegeversuch  "))
            .toBe("Kerbschlagbiegeversuch");
    });

    it("keeps written text and adds one separating space", () => {
        expect(appendDictation("Bitte prüfen   ", "  Seite drei."))
            .toBe("Bitte prüfen Seite drei.");
    });

    it("ignores an empty transcript", () => {
        expect(appendDictation("Bleibt stehen", "   ")).toBe("Bleibt stehen");
    });

    it("joins PCM blocks without gaps", () => {
        expect([...joinPcm([
            new Int16Array([1, 2]), new Int16Array([3, 4]),
        ])]).toEqual([1, 2, 3, 4]);
    });

    it("measures silence and speech in normalized units", () => {
        expect(pcmRms(new Int16Array(50))).toBe(0);
        expect(pcmRms(new Int16Array([16384, -16384]))).toBeCloseTo(0.5);
    });

    it("prefers a quiet seam near the back of a full slice", () => {
        const samples = loud(5);
        samples.fill(0, 16000 * 4, 16000 * 4.25);
        const cut = quietCut(samples);

        expect(cut).toBeGreaterThanOrEqual(16000 * 4);
        expect(cut).toBeLessThanOrEqual(16000 * 4.4);
    });
});

describe("recording lifecycle", () => {
    it("fails cleanly when the browser audio clock cannot start", async () => {
        const getUserMedia = vi.fn();
        vi.stubGlobal("navigator", { mediaDevices: { getUserMedia } });
        audioMock.prepareContext.mockRejectedValue(new Error("suspended"));

        const speech = useSpeechInput(vi.fn());
        await speech.start();

        expect(getUserMedia).not.toHaveBeenCalled();
        expect(speech.busy.value).toBe(false);
        expect(speech.error.value).toBe("agent.speech.failed");
        speech.discard();
    });

    it("closes the stream when audio initialization fails", async () => {
        const audio = mediaStream();
        vi.stubGlobal("navigator", {
            mediaDevices: { getUserMedia: vi.fn().mockResolvedValue(audio.value) },
        });
        audioMock.create.mockRejectedValue(new Error("unsupported recorder"));

        const speech = useSpeechInput(vi.fn());
        await speech.start();

        expect(audio.stop).toHaveBeenCalledOnce();
        expect(speech.recording.value).toBe(false);
        expect(speech.busy.value).toBe(false);
        expect(speech.error.value).toBe("agent.speech.failed");
        speech.discard();
    });

    it("starts only one permission request per field", async () => {
        const audio = mediaStream();
        const getUserMedia = vi.fn().mockResolvedValue(audio.value);
        vi.stubGlobal("navigator", { mediaDevices: { getUserMedia } });
        installStreamers();

        const speech = useSpeechInput(vi.fn());
        await Promise.all([speech.start(), speech.start()]);

        expect(getUserMedia).toHaveBeenCalledOnce();
        expect(speech.recording.value).toBe(true);
        speech.discard();
        expect(audio.stop).toHaveBeenCalledOnce();
    });

    it("moves recording ownership to the newly selected field", async () => {
        const firstAudio = mediaStream();
        const secondAudio = mediaStream();
        const getUserMedia = vi.fn()
            .mockResolvedValueOnce(firstAudio.value)
            .mockResolvedValueOnce(secondAudio.value);
        vi.stubGlobal("navigator", { mediaDevices: { getUserMedia } });
        installStreamers();

        const first = useSpeechInput(vi.fn());
        const second = useSpeechInput(vi.fn());
        await first.start();
        await second.start();

        expect(first.recording.value).toBe(false);
        expect(firstAudio.stop).toHaveBeenCalledOnce();
        expect(second.recording.value).toBe(true);
        first.discard();
        second.discard();
        expect(secondAudio.stop).toHaveBeenCalledOnce();
    });

    it("shows recognized words before the microphone is stopped", async () => {
        const audio = mediaStream();
        vi.stubGlobal("navigator", {
            mediaDevices: { getUserMedia: vi.fn().mockResolvedValue(audio.value) },
        });
        const streamers = installStreamers();
        vi.stubGlobal("fetch", vi.fn().mockResolvedValue(
            response("Die Naht ist geprüft.")));
        const onText = vi.fn();
        const speech = useSpeechInput(onText);
        await speech.start();

        streamers.callbacks[0](loud());
        await vi.waitFor(() => expect(onText)
            .toHaveBeenCalledWith("Die Naht ist geprüft."));

        expect(speech.recording.value).toBe(true);
        expect(audio.stop).not.toHaveBeenCalled();
        speech.discard();
    });

    it("does not discard quiet speech below the pause detector threshold", async () => {
        const audio = mediaStream();
        vi.stubGlobal("navigator", {
            mediaDevices: { getUserMedia: vi.fn().mockResolvedValue(audio.value) },
        });
        const streamers = installStreamers();
        const fetchRequest = vi.fn().mockResolvedValue(response("Leise erkannt."));
        vi.stubGlobal("fetch", fetchRequest);
        const speech = useSpeechInput(vi.fn());
        await speech.start();

        const quietSpeech = new Int16Array(16000 * 4);
        quietSpeech.fill(400);
        streamers.callbacks[0](quietSpeech);
        await vi.waitFor(() => expect(fetchRequest).toHaveBeenCalledOnce());

        speech.discard();
    });

    it("serializes slices and sends the preceding words as context", async () => {
        const audio = mediaStream();
        vi.stubGlobal("navigator", {
            mediaDevices: { getUserMedia: vi.fn().mockResolvedValue(audio.value) },
        });
        const streamers = installStreamers();
        let resolveFirst!: (value: Response) => void;
        const first = new Promise<Response>((resolve) => { resolveFirst = resolve; });
        const fetchRequest = vi.fn()
            .mockReturnValueOnce(first)
            .mockResolvedValueOnce(response("Zweiter Abschnitt."));
        vi.stubGlobal("fetch", fetchRequest);
        const onText = vi.fn();
        const speech = useSpeechInput(onText);
        await speech.start();

        streamers.callbacks[0](loud());
        streamers.callbacks[0](loud());
        expect(fetchRequest).toHaveBeenCalledOnce();

        resolveFirst(response("Erster Abschnitt."));
        await vi.waitFor(() => expect(fetchRequest).toHaveBeenCalledTimes(2));
        await vi.waitFor(() => expect(onText).toHaveBeenCalledTimes(2));
        const secondBody = fetchRequest.mock.calls[1][1].body as FormData;

        expect(secondBody.get("context")).toBe("Erster Abschnitt.");
        expect(onText.mock.calls.map((call) => call[0])).toEqual([
            "Erster Abschnitt.", "Zweiter Abschnitt.",
        ]);
        speech.discard();
    });

    it("retries one failed slice without showing a transient error", async () => {
        const audio = mediaStream();
        vi.stubGlobal("navigator", {
            mediaDevices: { getUserMedia: vi.fn().mockResolvedValue(audio.value) },
        });
        const streamers = installStreamers();
        vi.stubGlobal("fetch", vi.fn()
            .mockRejectedValueOnce(new Error("briefly unavailable"))
            .mockResolvedValueOnce(response("Wieder da.")));
        const onText = vi.fn();
        const speech = useSpeechInput(onText);
        await speech.start();

        streamers.callbacks[0](loud());
        await vi.waitFor(() => expect(onText).toHaveBeenCalledWith("Wieder da."));

        expect(speech.error.value).toBeNull();
        speech.discard();
    });

    it("does not retry a rejected request that cannot recover", async () => {
        const audio = mediaStream();
        vi.stubGlobal("navigator", {
            mediaDevices: { getUserMedia: vi.fn().mockResolvedValue(audio.value) },
        });
        const streamers = installStreamers();
        const fetchRequest = vi.fn().mockResolvedValue(response("", 400));
        vi.stubGlobal("fetch", fetchRequest);
        const speech = useSpeechInput(vi.fn());
        await speech.start();

        streamers.callbacks[0](loud());
        await vi.waitFor(() => expect(speech.error.value)
            .toBe("agent.speech.failed"));

        expect(fetchRequest).toHaveBeenCalledOnce();
        speech.discard();
    });

    it("flushes the pending audio tail before the final request", async () => {
        const audio = mediaStream();
        vi.stubGlobal("navigator", {
            mediaDevices: { getUserMedia: vi.fn().mockResolvedValue(audio.value) },
        });
        const streamers = installStreamers();
        const fetchRequest = vi.fn().mockResolvedValue(response("Satzende."));
        vi.stubGlobal("fetch", fetchRequest);
        const onText = vi.fn();
        const speech = useSpeechInput(onText);
        await speech.start();
        streamers.flushes[0].mockImplementation(async () => {
            const shortEnding = new Int16Array(1600);
            shortEnding.fill(12000);
            streamers.callbacks[0](shortEnding);
        });

        speech.stop();
        await vi.waitFor(() => expect(onText).toHaveBeenCalledWith("Satzende."));

        expect(streamers.flushes[0]).toHaveBeenCalledOnce();
        expect(audioMock.pcm16ToWav).toHaveBeenCalledWith(
            expect.objectContaining({ length: 5600 }));
        speech.discard();
    });

    it("reports silence only after every empty live slice has drained", async () => {
        const audio = mediaStream();
        vi.stubGlobal("navigator", {
            mediaDevices: { getUserMedia: vi.fn().mockResolvedValue(audio.value) },
        });
        const streamers = installStreamers();
        vi.stubGlobal("fetch", vi.fn().mockResolvedValue(response("")));
        const speech = useSpeechInput(vi.fn());
        await speech.start();
        streamers.callbacks[0](new Int16Array(16000));

        speech.stop();
        expect(speech.error.value).toBeNull();
        await vi.waitFor(() => expect(speech.busy.value).toBe(false));

        expect(speech.error.value).toBe("agent.speech.silent");
        speech.discard();
    });

    it("discards an open recording when its field disappears", async () => {
        const audio = mediaStream();
        vi.stubGlobal("navigator", {
            mediaDevices: { getUserMedia: vi.fn().mockResolvedValue(audio.value) },
        });
        const streamers = installStreamers();
        const onText = vi.fn();
        const speech = useSpeechInput(onText);
        await speech.start();
        speech.discard();

        expect(audio.stop).toHaveBeenCalledOnce();
        expect(streamers.closes[0]).toHaveBeenCalledOnce();
        expect(speech.recording.value).toBe(false);
        expect(speech.busy.value).toBe(false);
        expect(onText).not.toHaveBeenCalled();
    });

    it("aborts transcription when its field disappears", async () => {
        const audio = mediaStream();
        vi.stubGlobal("navigator", {
            mediaDevices: { getUserMedia: vi.fn().mockResolvedValue(audio.value) },
        });
        const streamers = installStreamers();
        let signal: AbortSignal | undefined;
        const fetchRequest = vi.fn((_url: string, init: RequestInit) =>
            new Promise<Response>((_resolve, reject) => {
                signal = init.signal as AbortSignal;
                signal.addEventListener("abort", () => reject(new Error("aborted")));
            }));
        vi.stubGlobal("fetch", fetchRequest);

        const onText = vi.fn();
        const speech = useSpeechInput(onText);
        await speech.start();
        streamers.callbacks[0](loud());
        await vi.waitFor(() => expect(fetchRequest).toHaveBeenCalledOnce());
        speech.discard();

        expect(signal?.aborted).toBe(true);
        expect(speech.busy.value).toBe(false);
        expect(onText).not.toHaveBeenCalled();
    });
});
