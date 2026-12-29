"""Ask for a grammatical speaker independently of the original attribution."""

from pydantic import BaseModel, ConfigDict

from n2s.core.ids import sha256_text
from n2s.core.io import dump_canonical_json
from n2s.core.models_internal import Issue
from n2s.llm import (
    ContextOverflow,
    LLMClient,
    LLMOutputInvalid,
    LLMTransportError,
    PrivacyBlocked,
    Sampling,
)
from n2s.llm.prompts import load_prompt


class SpeakerProof(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True)
    subject: str | None
    evidence: str | None


class CheckedAction(BaseModel):
    key: str
    proof: SpeakerProof


def check_action(
    *,
    llm: LLMClient | None,
    model_key: str,
    sid: str,
    sentence: str,
    quote: str,
    subject: str,
    cached: CheckedAction | None,
    issues: list[Issue],
) -> CheckedAction | None:
    """Cache the independent reading, never a character ID or permission to edit."""
    prompt = load_prompt("s4_speaker_evidence", sentence=sentence, quote=quote)
    sampling = Sampling(temperature=0.0, purpose="speaker_evidence", max_tokens=512)
    key = sha256_text(dump_canonical_json([model_key, prompt.model_dump(), sampling.model_dump()]))
    if cached and cached.key == key:
        proof = cached.proof
    elif llm is not None:
        try:
            proof = llm.complete_structured(
                stage="s4_speaker_evidence",
                prompt=prompt,
                output_model=SpeakerProof,
                sampling=sampling,
            ).value
        except (ContextOverflow, LLMTransportError, LLMOutputInvalid, PrivacyBlocked) as error:
            issues.append(
                Issue(level="warning", code="S4_SPEAKER_REQUEST", location=sid, message=str(error))
            )
            return None
    else:
        return None
    if proof.subject is None and proof.evidence is None:
        return CheckedAction(key=key, proof=proof)
    # A matching name anywhere in the passage is insufficient. Require the entire
    # reporting clause, including action, argument and speech verb, verbatim.
    if proof.subject != subject or proof.evidence != sentence:
        return None
    return CheckedAction(key=key, proof=proof)
