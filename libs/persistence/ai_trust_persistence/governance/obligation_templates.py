"""Obligation templates per (risk tier, org_role) for the EU AI Act.

Source of truth for auto-generated obligations. When an assessment's obligations
are generated, the AI system's stored `tier` and `org_role` select the obligation
set.

The EU AI Act High and Limited sets are the **obligation clusters** translated
from the authoritative AI Act Requirements catalogue (see requirement_templates.py for
the per-requirement requirements). Each cluster is keyed by a stable `cluster_id`
(e.g. "P-RM", "D-LIM"). A cluster is only emitted for a given (tier, org_role)
when at least one of its requirements survives `requirements_for(cluster_id, tier,
org_role)` — this is where the risk-tier filter, the role filter and the "Risk =
All" rule all live (a single source of truth, in requirement_templates.py).

Hardcoded because the regulations are law, not configuration.
"""

from __future__ import annotations

from ai_trust_persistence.governance.requirement_templates import requirements_for

# --- EU AI Act: High / Limited obligation clusters ---------------------------
# Display metadata only. article_ref is the primary article shown for the cluster;
# whether a cluster is applicable to a (tier, org_role) is decided by whether its
# requirements survive the filter, not by any field here. Titles are the cluster names
# from the "Obligation" column of the AI Act Requirements catalogue verbatim; for
# the clusters the catalogue leaves unnamed, a concise title is derived from the
# cluster's theme. Clusters carry no description of their own — the catalogue
# defines descriptive text only per requirement, so that text lives on the requirements
# (see requirement_templates.py); the obligation is purely a titled grouping.
_EU_CLUSTERS = [
    # ----- Provider -----
    {
        "cluster_id": "P-RM",
        "role": "provider",
        "article_ref": "Art. 9 EU AI Act",
        "title": "Risk Management System (Providers)",
    },
    {
        "cluster_id": "P-DG",
        "role": "provider",
        "article_ref": "Art. 10 EU AI Act",
        "title": "Data and Data Governance (Providers)",
    },
    {
        "cluster_id": "P-TD",
        "role": "provider",
        "article_ref": "Art. 11 EU AI Act",
        "title": "Technical Documentation (Providers)",
    },
    {
        "cluster_id": "P-RK",
        "role": "provider",
        "article_ref": "Art. 12 EU AI Act",
        "title": "Logging and Log Retention (Providers)",
    },
    {
        "cluster_id": "P-TR",
        "role": "provider",
        "article_ref": "Art. 13 EU AI Act",
        "title": "Information Sharing between Provider and Deployer (Providers)",
    },
    {
        "cluster_id": "P-HO",
        "role": "provider",
        "article_ref": "Art. 14 EU AI Act",
        "title": "Human Oversight (Providers)",
    },
    {
        "cluster_id": "P-AR",
        "role": "provider",
        "article_ref": "Art. 15 EU AI Act",
        "title": "Accuracy, Robustness and Cybersecurity (Providers)",
    },
    {
        "cluster_id": "P-QMS",
        "role": "provider",
        "article_ref": "Art. 17 EU AI Act",
        "title": "Quality Management System (Providers)",
    },
    {
        "cluster_id": "P-CA",
        "role": "provider",
        "article_ref": "Art. 43, 47 EU AI Act",
        "title": "Conformity Assessment, Declaration of Conformity, CE marking (Providers)",
    },
    {
        "cluster_id": "P-CE",
        "role": "provider",
        "article_ref": "Art. 48 EU AI Act",
        "title": "CE-Marking (Providers)",
    },
    {
        "cluster_id": "P-REG",
        "role": "provider",
        "article_ref": "Art. 49 EU AI Act",
        "title": "Registration in EU Database (Providers)",
    },
    {
        "cluster_id": "P-CAI",
        "role": "provider",
        "article_ref": "Art. 20 EU AI Act",
        "title": "Corrective Actions and Duty of Information (Providers)",
    },
    {
        "cluster_id": "P-PMM",
        "role": "provider",
        "article_ref": "Art. 72 EU AI Act",
        "title": "Post Market Monitoring (Providers)",
    },
    {
        "cluster_id": "P-ACC",
        "role": "provider",
        "article_ref": "Art. 16 EU AI Act",
        "title": "Accessibility (Providers)",
    },
    {
        "cluster_id": "P-INC",
        "role": "provider",
        "article_ref": "Art. 73 EU AI Act",
        "title": "Reporting of Serious Incidents (Providers)",
    },
    {
        "cluster_id": "P-LIM",
        "role": "provider",
        "article_ref": "Art. 50 EU AI Act",
        "title": "Transparency Obligations (Provider)",
    },
    # ----- Deployer -----
    {
        "cluster_id": "D-TOM",
        "role": "deployer",
        "article_ref": "Art. 26(1) EU AI Act",
        "title": "Technical and Organisational Measures (Deployers)",
    },
    {
        "cluster_id": "D-HO",
        "role": "deployer",
        "article_ref": "Art. 26(2) EU AI Act",
        "title": "Delegation of Human Oversight (Deployers)",
    },
    {
        "cluster_id": "D-ID",
        "role": "deployer",
        "article_ref": "Art. 26(4) EU AI Act",
        "title": "Obligations regarding Input Data (Deployers)",
    },
    {
        "cluster_id": "D-OMI",
        "role": "deployer",
        "article_ref": "Art. 26(5) EU AI Act",
        "title": "Operational Monitoring (Deployers)",
    },
    {
        "cluster_id": "D-IE",
        "role": "deployer",
        "article_ref": "Art. 26(7) EU AI Act",
        "title": "Duty to Inform Employees (Deployers)",
    },
    {
        "cluster_id": "D-FIO",
        "role": "deployer",
        "article_ref": "Art. 26 EU AI Act",
        "title": "Duty to inform Individuals of Decision-Making (Deployers)",
    },
    {
        "cluster_id": "D-RL",
        "role": "deployer",
        "article_ref": "Art. 26(6) EU AI Act",
        "title": "Retention of Logs (Deployers)",
    },
    {
        "cluster_id": "D-DPIA",
        "role": "deployer",
        "article_ref": "Art. 26(11) EU AI Act",
        "title": "DPIA (Deployers)",
    },
    {
        "cluster_id": "D-FRIA",
        "role": "deployer",
        "article_ref": "Art. 27 EU AI Act",
        "title": "FRIA (Deployers)",
    },
    {
        "cluster_id": "D-REG",
        "role": "deployer",
        "article_ref": "Art. 49 EU AI Act",
        "title": "Registration in EU Database (Deployers)",
    },
    {
        "cluster_id": "D-LIM",
        "role": "deployer",
        "article_ref": "Art. 50 EU AI Act",
        "title": "Transparency Obligations (Deployers)",
    },
]


_TRANSPARENCY_CLUSTERS = frozenset({"P-LIM", "D-LIM"})


def obligations_for(
    framework_id: str,
    tier: str,
    org_role: str = "provider",
    *,
    transparency: bool = False,
) -> list[dict]:
    """Return the obligation template list for a framework + risk tier + org_role.

    For the EU AI Act at High/Limited tiers, obligation clusters are emitted only
    when at least one of their requirements survives the (tier, org_role) filter — so
    provider systems get the provider set, deployer systems get the deployer set,
    a "both" system gets the union of the two, and unsupported roles
    (importer/distributor) get an empty list.

    When `transparency=True` (Art. 50 applies — CO issued transparency obligations,
    or the system is a chatbot / generates synthetic content), the P-LIM / D-LIM
    clusters are added regardless of tier (except prohibited, where transparency
    cannot apply). This is orthogonal to the high/limited tier gate.

    Returns an empty list when no obligations apply. Callers treat an empty result
    as "no obligations to generate".
    """
    include_transparency = (
        framework_id == "FRM-EU-AI-ACT" and transparency and tier != "prohibited"
    )
    if framework_id == "FRM-EU-AI-ACT" and (
        tier in ("high", "transparency") or include_transparency
    ):
        result: list[dict] = []
        for c in _EU_CLUSTERS:
            if org_role == "both":
                if c["role"] not in ("provider", "deployer"):
                    continue
            elif c["role"] != org_role:
                continue
            is_lim = c["cluster_id"] in _TRANSPARENCY_CLUSTERS
            # Transparency clusters: include only when transparency flag is set.
            # Non-transparency clusters: include only for high/limited tiers.
            if is_lim and not include_transparency:
                continue
            if not is_lim and tier not in ("high", "transparency"):
                continue
            # Probe with the effective tier for this cluster: LIM clusters need
            # "transparency" to pass _tier_allows even when the assessed tier is "minimal_no".
            probe_tier = "transparency" if is_lim else tier
            if requirements_for(c["cluster_id"], probe_tier, org_role):
                result.append(
                    {
                        "cluster_id": c["cluster_id"],
                        "title": c["title"],
                        "article_ref": c["article_ref"],
                    }
                )
        return result

    return []
