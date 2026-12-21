"""How a step decodes — the sampler, as a step parameter.

Every model call this engine makes used to send three options: `num_ctx`,
`num_predict` and `temperature`, and the temperature defaulted to **0.0**.
Greedy decoding is not a neutral choice and it is not "the deterministic one".
For the Qwen family this deployment runs it is the documented way to break the
model: the model card says in as many words not to use greedy decoding, because
it degrades quality and produces endless repetitions. `mpa_corpus.repetition`
describes why the loop is a fixed point once you are in it; this module is
about not getting there.

**Two presets, because there are two kinds of answer.**

`PROSE` is for a step whose output is language — a page transcribed, a crop
described, a description reviewed. It follows the model family's own
recommendation (`temperature` 0.6, `top_p` 0.95, `top_k` 20) and adds a mild
repetition penalty.

`STRUCTURED` is for a step whose output is a FORM — JSON from an extraction, an
outcome id from a classifier, block ids from the linker. It deliberately runs
its repetition penalty at 1.0, i.e. **off**, and that is not an oversight: JSON
is built out of tokens that have to repeat. Every field name, every `"`, every
`, ` is a token the penalty would push down, and a penalty strong enough to
break a decoder loop is strong enough to make a model close a string early or
invent a field name it has not used yet. What keeps a structured step out of a
loop instead is a low `min_p` floor with a little temperature above it — enough
noise to leave a cycle, not enough to change which field gets filled — plus the
detector, which is why the detector exists.

**The seed is derived, not random.** Leaving greedy decoding costs
reproducibility unless something replaces it, and for this engine
reproducibility is not a nicety: a `step_key` is a promise that the same
configuration over the same input produced the row you are reading. So a call
without an explicit seed gets one derived from the prompt (`derive_seed`) —
same step, same input, same answer, and no `argmax` anywhere. A retry after a
detected loop is the one place that deliberately breaks it, by asking for a
DIFFERENT seed, and it says so in what it returns.

The module is pure data and stdlib on purpose: the node catalogue needs the
defaults to declare its parameters, and the host needs them to reach the model,
and "no `backend` import in the package" means the one definition both read
lives here.
"""
from __future__ import annotations

import hashlib
from dataclasses import dataclass, replace

#: Ceiling for a derived seed. Ollama takes a 32-bit signed seed; staying well
#: inside it costs nothing and avoids arguing with any server about the edge.
_SEED_MAX = 2 ** 31 - 1


@dataclass(frozen=True)
class Sampling:
    """The decoding parameters of one call.

    `repeat_penalty` / `repeat_last_n` are the native Ollama spelling;
    `presence_penalty` is what an OpenAI-compatible service understands. They
    are two vocabularies for one intent — suppress a repeat — and each route
    sends the ones its server knows rather than a translation of the other
    (a multiplicative logit penalty and an additive one are not the same
    number, and pretending they are is how a value gets tuned on one route and
    silently mistuned on the other).
    """

    temperature: float = 0.6
    top_p: float = 0.95
    top_k: int = 20
    min_p: float = 0.0
    repeat_penalty: float = 1.1
    repeat_last_n: int = 64
    presence_penalty: float = 1.0
    #: None means "derive one from the prompt" — see the module docstring.
    seed: int | None = None

    def as_options(self) -> dict:
        """The `options` block of a native Ollama request."""
        opts = {
            "temperature": float(self.temperature),
            "top_p": float(self.top_p),
            "top_k": int(self.top_k),
            "min_p": float(self.min_p),
            "repeat_penalty": float(self.repeat_penalty),
            "repeat_last_n": int(self.repeat_last_n),
        }
        if self.seed is not None:
            opts["seed"] = int(self.seed)
        return opts

    def as_openai(self) -> dict:
        """The sampling fields of an OpenAI-compatible request.

        Only fields the OpenAI schema itself defines. `top_k` and `min_p` are
        left out although both local services (vLLM, llama.cpp) happen to
        accept them: this route is the one that reaches a service the operator
        configured, and a request rejected wholesale for an unknown field would
        take the step down rather than decode it slightly differently.
        """
        out: dict = {"temperature": float(self.temperature),
                     "top_p": float(self.top_p)}
        if self.presence_penalty:
            out["presence_penalty"] = float(self.presence_penalty)
        if self.seed is not None:
            out["seed"] = int(self.seed)
        return out

    def seeded(self, prompt: str) -> "Sampling":
        """This sampler with its seed resolved — the derived one when none was
        set, so the call is reproducible without being greedy."""
        if self.seed is not None:
            return self
        return replace(self, seed=derive_seed(prompt))

    def escalate(self, attempt: int) -> "Sampling":
        """The sampler for retry number `attempt` (1-based) after a detected
        loop.

        A different seed FIRST, because that alone moves the trajectory off the
        cycle without changing the character of the answer. Temperature only
        creeps up, and stops: a step that needs 1.2 to produce non-repeating
        text is a step with a broken prompt or a broken input, and hiding that
        behind ever wilder sampling turns a loud failure into a quiet bad
        answer.
        """
        seed = ((self.seed or 0) + attempt * 7919) % _SEED_MAX
        return replace(self, seed=seed,
                       temperature=min(float(self.temperature) + 0.1 * attempt,
                                       0.9),
                       repeat_penalty=min(float(self.repeat_penalty) + 0.05 * attempt,
                                          1.25))


#: Language out: a transcription, a description, a review.
PROSE = Sampling()

#: A form out: JSON, an outcome id, a list of block ids. See the module
#: docstring for why the repetition penalty is off here.
STRUCTURED = Sampling(temperature=0.2, top_p=0.9, top_k=20, min_p=0.05,
                      repeat_penalty=1.0, repeat_last_n=0,
                      presence_penalty=0.0)


def derive_seed(prompt: str) -> int:
    """A stable seed for a prompt.

    `hash()` would have done except that Python salts it per process, so the
    same step over the same page would decode differently after a restart —
    exactly the reproducibility this is here to keep.
    """
    digest = hashlib.blake2b(prompt.encode("utf-8", "replace"),
                             digest_size=8).digest()
    return int.from_bytes(digest, "big") % _SEED_MAX


def from_params(params: dict, *, fallback: Sampling = PROSE) -> Sampling:
    """The sampler a node's parameters describe.

    A missing key takes the preset's value rather than the dataclass default:
    a structured step whose `repeat_penalty` a caller did not pass must not
    quietly acquire the prose one.
    """
    def _f(key: str, default: float) -> float:
        val = params.get(key)
        return default if val is None else float(val)

    def _i(key: str, default: int) -> int:
        val = params.get(key)
        return default if val is None else int(val)

    return Sampling(
        temperature=_f("temperature", fallback.temperature),
        top_p=_f("top_p", fallback.top_p),
        top_k=_i("top_k", fallback.top_k),
        min_p=_f("min_p", fallback.min_p),
        repeat_penalty=_f("repeat_penalty", fallback.repeat_penalty),
        repeat_last_n=_i("repeat_last_n", fallback.repeat_last_n),
        presence_penalty=_f("presence_penalty", fallback.presence_penalty),
    )
