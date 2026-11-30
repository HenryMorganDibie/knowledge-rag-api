"""Claim-level verification: numbers, negation, coverage, citation presence, and policy."""

import pytest

from verification.verifier import split_claims, verify

CHUNKS = [
    {"content": "The MLRO files a suspicious activity report with the Financial Intelligence Unit within 30 days "
                "of the initial detection of the suspicious activity."},
    {"content": "Employees must not tell the customer that a report has been made. Tipping off is a criminal offence."},
]


def test_split_claims_keeps_markers_with_their_sentence():
    claims = split_claims("Reports are filed within 30 days [1]. Tipping off is an offence. [2] Done.")
    assert [c.citations for c in claims] == [[1], [2], []]
    trailing = split_claims("Restart the worker nightly. [1]")
    assert len(trailing) == 1 and trailing[0].citations == [1]
    multi = split_claims("First fact here. [1][2] Second fact here. [3]")
    assert [c.citations for c in multi] == [[1, 2], [3]]
    assert claims[0].text == "Reports are filed within 30 days."
    assert claims[1].raw.endswith("[2]")


@pytest.mark.asyncio
async def test_supported_claims_verify():
    v = await verify("The MLRO files a suspicious activity report within 30 days of initial detection [1].",
                     CHUNKS, mode="strict", verifier="lexical")
    assert v.status == "verified" and v.claims[0].status == "supported"


@pytest.mark.asyncio
async def test_wrong_number_is_unsupported_even_with_high_overlap():
    v = await verify("The MLRO files a suspicious activity report within 14 days of initial detection [1].",
                     CHUNKS, mode="annotate", verifier="lexical")
    assert v.claims[0].status == "unsupported" and "14" in v.claims[0].reason
    assert v.status == "unverified" and v.answer.startswith("The MLRO")    # annotate keeps the text


@pytest.mark.asyncio
async def test_flipped_negation_is_unsupported():
    v = await verify("Employees must tell the customer that a report has been made [2].",
                     CHUNKS, mode="annotate", verifier="lexical")
    assert v.claims[0].status == "unsupported" and "negation" in v.claims[0].reason


@pytest.mark.asyncio
async def test_strict_mode_drops_unsupported_and_uncited_claims():
    text = ("The MLRO files a suspicious activity report within 30 days of initial detection [1]. "
            "Reports are also copied to the board every Friday afternoon. "
            "Fines for late filing reach five million euros [2].")
    v = await verify(text, CHUNKS, mode="strict", verifier="lexical")
    assert [c.status for c in v.claims] == ["supported", "uncited", "unsupported"]
    assert v.status == "partial"
    assert v.answer == "The MLRO files a suspicious activity report within 30 days of initial detection [1]."


@pytest.mark.asyncio
async def test_strict_mode_abstains_when_nothing_survives():
    v = await verify("Late filing costs five million euros [1].", CHUNKS, mode="strict", verifier="lexical")
    assert v.status == "abstained" and v.answer == ""


@pytest.mark.asyncio
async def test_llm_verifier_falls_back_to_lexical_without_a_model(monkeypatch):
    from core.config import settings
    monkeypatch.setattr(settings, "LLM_PROVIDER", "extractive")
    v = await verify("The MLRO files a suspicious activity report within 30 days of initial detection [1].",
                     CHUNKS, verifier="llm")
    assert v.verifier == "lexical (llm unavailable)" and v.status == "verified"


@pytest.mark.asyncio
async def test_llm_verdict_cannot_overrule_missing_number(monkeypatch):
    from verification import verifier as mod

    class FakeLLM:
        generative = True
        name, model = "fake", "fake"

        async def complete(self, system, user, max_tokens=None):
            return '{"verdicts": [{"claim": 1, "supported": true, "reason": "paraphrase"}]}'

    monkeypatch.setattr("providers.llm.get_llm", lambda: FakeLLM())
    v = await mod.verify("Reports go to the FIU within 14 days of detection [1].", CHUNKS, verifier="llm",
                         mode="annotate")
    assert v.verifier == "llm" and v.claims[0].status == "unsupported"
