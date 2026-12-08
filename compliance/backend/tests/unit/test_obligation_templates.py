"""Unit tests for obligation_templates.obligations_for() and ids.new_id()."""

from __future__ import annotations

import re

from ai_trust_persistence.governance.obligation_templates import obligations_for
from app.ids import new_id

# ---------------------------------------------------------------------------
# new_id
# ---------------------------------------------------------------------------


def test_new_id_has_correct_prefix():
    assert new_id("ASS").startswith("ASS-")


def test_new_id_correct_length():
    # "ASS-" (4) + 8 hex chars = 12
    assert len(new_id("ASS")) == 12


def test_new_id_hex_suffix():
    suffix = new_id("OBL").split("-")[1]
    assert re.fullmatch(r"[0-9A-F]{8}", suffix)


def test_new_id_unique():
    ids = {new_id("REQ") for _ in range(100)}
    assert len(ids) == 100


def test_new_id_different_prefixes():
    assert new_id("ASS").startswith("ASS-")
    assert new_id("OBL").startswith("OBL-")
    assert new_id("REQ").startswith("REQ-")
    assert new_id("EVD").startswith("EVD-")


# ---------------------------------------------------------------------------
# obligations_for — EU AI Act High / Limited (CSV catalogue, role-aware)
# ---------------------------------------------------------------------------


def test_eu_high_risk_provider_count():
    # Provider is the default org_role.
    obs = obligations_for("FRM-EU-AI-ACT", "high")
    assert len(obs) == 15


def test_eu_high_risk_deployer_count():
    obs = obligations_for("FRM-EU-AI-ACT", "high", "deployer")
    assert len(obs) == 10


def test_eu_high_risk_has_required_fields():
    for ob in obligations_for("FRM-EU-AI-ACT", "high"):
        assert ob["title"]
        assert ob["article_ref"]
        assert ob["cluster_id"]
        # Clusters carry no description of their own — descriptive text lives on
        # the requirement-level controls, not the obligation.
        assert "description" not in ob


def test_eu_high_risk_provider_article_refs():
    refs = {ob["article_ref"] for ob in obligations_for("FRM-EU-AI-ACT", "high")}
    assert "Art. 9 EU AI Act" in refs
    assert "Art. 14 EU AI Act" in refs
    assert "Art. 73 EU AI Act" in refs


def test_eu_high_risk_deployer_article_refs():
    refs = {
        ob["article_ref"] for ob in obligations_for("FRM-EU-AI-ACT", "high", "deployer")
    }
    assert "Art. 26 EU AI Act" in refs
    assert "Art. 27 EU AI Act" in refs
    # Provider-only clusters must not leak into the deployer set.
    assert "Art. 9 EU AI Act" not in refs


def test_eu_high_importer_is_empty():
    assert obligations_for("FRM-EU-AI-ACT", "high", "importer") == []


def test_eu_high_distributor_is_empty():
    assert obligations_for("FRM-EU-AI-ACT", "high", "distributor") == []


def test_eu_high_both_is_union_of_provider_and_deployer():
    # An organisation that both develops and uses the system carries both roles'
    # obligations — the generated set is the union of the provider + deployer sets.
    both = obligations_for("FRM-EU-AI-ACT", "high", "both")
    provider = obligations_for("FRM-EU-AI-ACT", "high", "provider")
    deployer = obligations_for("FRM-EU-AI-ACT", "high", "deployer")
    assert len(both) == len(provider) + len(deployer) == 25
    both_ids = {ob["cluster_id"] for ob in both}
    assert both_ids == {ob["cluster_id"] for ob in provider} | {
        ob["cluster_id"] for ob in deployer
    }
    # Both provider-only (Art. 9) and deployer-only (Art. 27 FRIA) clusters appear.
    refs = {ob["article_ref"] for ob in both}
    assert "Art. 9 EU AI Act" in refs
    assert "Art. 27 EU AI Act" in refs


def test_eu_limited_both_is_union_of_provider_and_deployer():
    both = obligations_for("FRM-EU-AI-ACT", "transparency", "both")
    provider = obligations_for("FRM-EU-AI-ACT", "transparency", "provider")
    deployer = obligations_for("FRM-EU-AI-ACT", "transparency", "deployer")
    assert len(both) == len(provider) + len(deployer) == 1


def test_eu_limited_provider_count():
    # Art. 50 (P-LIM) only emitted when transparency=True; without it only P-REG applies.
    obs = obligations_for("FRM-EU-AI-ACT", "transparency")
    assert len(obs) == 1


def test_eu_limited_deployer_count():
    # No deployer obligations at transparency tier without transparency flag.
    obs = obligations_for("FRM-EU-AI-ACT", "transparency", "deployer")
    assert len(obs) == 0


def test_eu_limited_provider_article_refs():
    refs = {
        ob["article_ref"] for ob in obligations_for("FRM-EU-AI-ACT", "transparency")
    }
    assert "Art. 49 EU AI Act" in refs
    assert "Art. 50 EU AI Act" not in refs


def test_eu_limited_provider_includes_all_risk_cluster():
    # P-REG carries a "Risk = All" requirement, so it applies at transparency risk too.
    ids = {ob["cluster_id"] for ob in obligations_for("FRM-EU-AI-ACT", "transparency")}
    assert "P-REG" in ids


def test_eu_limited_transparency_adds_art50_provider():
    obs = obligations_for("FRM-EU-AI-ACT", "transparency", transparency=True)
    ids = {o["cluster_id"] for o in obs}
    assert "P-LIM" in ids
    assert len(obs) == 2


def test_eu_limited_transparency_adds_art50_deployer():
    obs = obligations_for(
        "FRM-EU-AI-ACT", "transparency", "deployer", transparency=True
    )
    assert any(o["cluster_id"] == "D-LIM" for o in obs)


def test_eu_limited_transparency_both_union():
    both = obligations_for("FRM-EU-AI-ACT", "transparency", "both", transparency=True)
    provider = obligations_for(
        "FRM-EU-AI-ACT", "transparency", "provider", transparency=True
    )
    deployer = obligations_for(
        "FRM-EU-AI-ACT", "transparency", "deployer", transparency=True
    )
    assert len(both) == len(provider) + len(deployer)


def test_eu_limited_importer_is_empty():
    assert obligations_for("FRM-EU-AI-ACT", "transparency", "importer") == []


# ---------------------------------------------------------------------------
# obligations_for — unknown framework / tier
# ---------------------------------------------------------------------------


def test_unknown_framework_returns_empty():
    assert obligations_for("FRM-UNKNOWN", "high") == []


def test_unknown_eu_tier_returns_empty():
    assert obligations_for("FRM-EU-AI-ACT", "unknown-tier") == []


def test_returns_independent_lists():
    a = obligations_for("FRM-EU-AI-ACT", "high")
    b = obligations_for("FRM-EU-AI-ACT", "high")
    a.clear()
    assert len(b) == 15
