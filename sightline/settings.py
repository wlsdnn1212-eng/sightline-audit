"""Shared settings: Meko ids, agent ids and paths."""

from __future__ import annotations

import os

# --- Meko -------------------------------------------------------------------
DATAPACK_ID = os.environ.get(
    "MEKO_DATAPACK_ID", "2f054b40-54f6-4c85-ba04-44add27dcddf"
)
MCP_URL = os.environ.get("MEKO_MCP_URL", "https://mcp.mekodata.ai/mcp")

# One conversation per decision is owned by the orchestrator agent so that the
# complete multi-agent trace stays in ONE Meko session (one Langfuse trace).
OWNER_AGENT = "sightline:orchestrator"     # owns the decision conversations
LIBRARIAN_AGENT = "sightline:librarian"    # uploads knowledge-base documents
EVIDENCE_AGENT = "sightline-evidence"      # trace attribution for searches
APPROVER_AGENT = "sightline-approver"      # writes the decision memory
BUDGET_AGENT = "sightline-budget"

RUN_LABEL = "sightline-riversea-q4"
SETUP_SESSION = f"{RUN_LABEL}-setup-kb"

# --- paths ------------------------------------------------------------------
REPO_DIR = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
DATA_DIR = os.path.join(REPO_DIR, "data")
POLICY_DIR = os.path.join(DATA_DIR, "policy")
POLICY_FILE = os.path.join(POLICY_DIR, "procurement_policy_v3.md")
VENDOR_FILE = os.path.join(POLICY_DIR, "vendor_register.md")
REQUESTS_FILE = os.path.join(DATA_DIR, "requests.json")
BUDGET_FILE = os.path.join(DATA_DIR, "budget.json")
FAULTS_FILE = os.path.join(DATA_DIR, "faults.json")
STATE_DIR = os.environ.get("SIGHTLINE_STATE_DIR", os.path.join(REPO_DIR, "state"))
EXPORT_DIR = os.environ.get("SIGHTLINE_EXPORT_DIR", os.path.join(REPO_DIR, "export"))

# --- knowledge-base queries (tuned against the real Meko retrieval) --------
POLICY_QUERY = (
    "All Purchasing and Delegation Policy clauses P-1 to P-10 thresholds approval "
    "quotes budget debarment conflict emergency sole source split completeness"
)
