"""Sightline workflow — runs the five-agent pre-screening through Meko.

For each purchase request the workflow writes one Meko conversation
(one decision trace) owned by ``sightline:orchestrator``.  Every agent role
adds its own turn with the structured result in the turn's metadata, so the
whole audit record can be rebuilt from Meko alone.
"""

from __future__ import annotations

import json
import os
import time
from datetime import datetime, timezone
from typing import Any

from . import agents, policy, settings as S
from .evidence import attach_refs, build_evidence

PHASES = ["intake", "evidence", "policy", "budget", "approver", "registrar"]


def now_iso() -> str:
    return datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%S.") + \
        f"{datetime.now(timezone.utc).microsecond // 1000:03d}Z"


class Ledger:
    """Q4 budget ledger; approvals commit funds so later checks see less."""

    def __init__(self, budget: dict, state: dict | None = None):
        self.meta = {"fiscal_year": budget["fiscal_year"], "quarter": budget["quarter"],
                     "as_of": budget["as_of"], "currency": budget["currency"], "source": budget["source"]}
        self.rows = {r["code"]: dict(r) for r in budget["cost_centres"]}
        self.commits: list[dict] = []
        if state:
            for code, rem in (state.get("remaining") or {}).items():
                if code in self.rows:
                    self.rows[code]["remaining"] = rem
            self.commits = list(state.get("commits") or [])

    def to_state(self) -> dict:
        return {"remaining": {c: r["remaining"] for c, r in self.rows.items()}, "commits": self.commits}

    def row(self, code: str) -> dict | None:
        return self.rows.get(code)

    def commits_for(self, code: str) -> list[str]:
        return [f'{c["decision_id"]} {policy.money(c["amount_usd"])}' for c in self.commits if c["cost_centre"] == code]

    def commit(self, code: str, amount: int, decision_id: str) -> None:
        if amount <= 0:
            return
        if code not in self.rows:
            return
        self.rows[code]["remaining"] -= amount
        self.commits.append({"decision_id": decision_id, "cost_centre": code, "amount_usd": amount})


class Workflow:
    def __init__(self, meko, datapack_id: str | None = None, state_dir: str | None = None,
                 run_label: str | None = None):
        self.meko = meko
        self.dp = datapack_id or S.DATAPACK_ID
        self.state_dir = state_dir or S.STATE_DIR
        os.makedirs(self.state_dir, exist_ok=True)
        self.run_label = run_label or S.RUN_LABEL

        with open(S.REQUESTS_FILE, encoding="utf-8") as fh:
            self.requests = {r["id"]: r for r in json.load(fh)["requests"]}
        with open(S.BUDGET_FILE, encoding="utf-8") as fh:
            self._budget_raw = json.load(fh)
        self.faults = {}
        if os.path.exists(S.FAULTS_FILE):
            with open(S.FAULTS_FILE, encoding="utf-8") as fh:
                self.faults = json.load(fh)

        self.conversations = self._read_state("conversations.json", {})
        self.outcomes = self._read_state("outcomes.json", {})
        ledger_state = self._read_state("ledger.json", None)
        self.ledger = Ledger(self._budget_raw, ledger_state)

    # ------------------------------------------------------------------ state files
    def _read_state(self, name: str, default: Any) -> Any:
        p = os.path.join(self.state_dir, name)
        if os.path.exists(p):
            with open(p, encoding="utf-8") as fh:
                return json.load(fh)
        return default

    def _write_state(self, name: str, obj: Any) -> None:
        p = os.path.join(self.state_dir, name)
        with open(p, "w", encoding="utf-8") as fh:
            json.dump(obj, fh, ensure_ascii=False, indent=1)

    def _save(self) -> None:
        self._write_state("conversations.json", self.conversations)
        self._write_state("outcomes.json", self.outcomes)
        self._write_state("ledger.json", self.ledger.to_state())

    # ------------------------------------------------------------------ Meko helpers
    def _call(self, tool: str, args: dict, tc: list | None = None, extra: dict | None = None) -> Any:
        t0 = time.perf_counter()
        res = self.meko.call_tool(tool, args)
        ms = round((time.perf_counter() - t0) * 1000.0, 1)
        if not res.get("ok", False):
            raise RuntimeError(f"Meko tool {tool} failed: {json.dumps(res.get('data'))[:400]}")
        if tc is not None:
            item = {"tool": tool, "ms": ms}
            if extra:
                item.update(extra)
            tc.append(item)
        return res.get("data")

    def _add_turn(self, cid: str, decision_id: str, phase: str, attempt: int, status: str,
                  turn: dict, data: dict, tool_calls: list, started_at: str, duration_ms: float,
                  tc: list | None = None) -> str:
        meta = {
            "v": 1, "kind": "sightline.turn", "decision_id": decision_id,
            "phase": phase, "step": agents.STEP[phase], "attempt": attempt, "status": status,
            "agent": phase, "agent_name": agents.AGENT_NAME[phase],
            "started_at": started_at, "duration_ms": round(duration_ms, 1),
            "tool_calls": tool_calls, "data": data,
        }
        args = {
            "conversation_id": cid, "agent_id": S.OWNER_AGENT,
            "input": turn["input"], "output": turn["output"],
            "reasoning": turn["reasoning"], "plan": turn["plan"],
            "seed": f"{self.run_label}:{decision_id}:{phase}:{attempt}",
            "metadata": json.dumps(meta, ensure_ascii=False),
            "datapack_id": self.dp,
        }
        res = None
        for attempt_i in range(4):
            t0 = time.perf_counter()
            res = self.meko.call_tool("conversation_add_message", args)
            if res.get("ok", False):
                if tc is not None:
                    tc.append({"tool": "conversation_add_message", "ms": round((time.perf_counter() - t0) * 1000, 1),
                               "phase": phase, "chars": len(turn["input"]) + len(turn["output"])})
                break
            err = json.dumps(res.get("data"))[:200]
            if "not_found" in err and attempt_i < 3:
                time.sleep(1.5)  # conversation_create can take a moment to become visible
                continue
            break
        if not res.get("ok", False):
            raise RuntimeError(f"conversation_add_message failed: {json.dumps(res.get('data'))[:300]}")
        return res["data"].get("message_id", "")

    def _conversation_create(self, req: dict, tc: list) -> str:
        meta = {"kind": "sightline.decision", "decision_id": req["id"], "run": self.run_label,
                "vendor": agents._vname(req), "amount_usd": int(req["amount_usd"]),
                "cost_centre": req["cost_centre"], "item": req["item"]}
        title = f'{req["id"]} · {req["item"]} · {agents._vname(req)} · {policy.money(int(req["amount_usd"]))}'
        t0 = time.perf_counter()
        data = self._call("conversation_create", {
            "agent_id": S.OWNER_AGENT, "session_id": f"{self.run_label}-{req['id'].lower()}",
            "title": title, "metadata": json.dumps(meta, ensure_ascii=False),
            "run_id": self.run_label, "datapack_id": self.dp,
        })
        tc.append({"tool": "conversation_create", "ms": round((time.perf_counter() - t0) * 1000, 1)})
        return data["id"]

    def _conversation_get(self, cid: str) -> dict:
        return self._call("conversation_get", {
            "conversation_id": cid, "agent_id": S.OWNER_AGENT, "include_messages": True,
            "limit": 100, "datapack_id": self.dp,
        })

    # ------------------------------------------------------------------ phases
    def _phase_intake(self, cid: str, state: dict) -> dict:
        req = state["request"]
        started = now_iso()
        t0 = time.perf_counter()
        check, missing = policy.intake_check(req)
        turn = agents.intake_turn(req, check, missing)
        dur = (time.perf_counter() - t0) * 1000
        msg_id = self._add_turn(cid, req["id"], "intake", 1, "ok", turn, turn["data"], [], started, dur)
        state["intake"] = turn["data"]
        state["intake"]["message_id"] = msg_id
        return state["intake"]

    def _phase_evidence(self, cid: str, state: dict, attempt: int) -> dict:
        req = state["request"]
        fault = self.faults.get(req["id"], {})
        if fault.get("phase") == "evidence" and attempt == 1:
            error = {"kind": fault.get("kind", "tool_timeout"),
                     "tool": fault.get("tool", "knowledgebase_search"),
                     "message": fault.get("message", "knowledgebase_search timed out (simulated)")}
            started = now_iso()
            turn = agents.evidence_failure_turn(req, error, attempt)
            msg_id = self._add_turn(cid, req["id"], "evidence", attempt, "failed", turn, turn["data"], [],
                                    started, 0.0)
            state["evidence"] = None
            state["failed"] = {"phase": "evidence", "attempt": attempt, "error": error, "message_id": msg_id}
            return state
        return self._run_evidence(cid, state, attempt)

    def _run_evidence(self, cid: str, state: dict, attempt: int) -> dict:
        req = state["request"]
        vname = agents._vname(req)
        amount = int(req["amount_usd"])
        started = now_iso()
        t0 = time.perf_counter()
        tc: list[dict] = []

        r1 = self._call("knowledgebase_search", {
            "query": S.POLICY_QUERY, "conversation_id": cid, "datapack_id": self.dp, "limit": 20,
            "agent_id": S.EVIDENCE_AGENT,
        }, tc, {"phase": "evidence", "label": "policy clauses"})
        policy_chunks = list(r1.get("results") or [])
        if tc:
            tc[-1]["hits"] = len(policy_chunks)

        r2 = self._call("knowledgebase_search", {
            "query": f"vendor register {vname} vendor status debarred Active list",
            "conversation_id": cid, "datapack_id": self.dp, "limit": 5, "agent_id": S.EVIDENCE_AGENT,
        }, tc, {"phase": "evidence", "label": "vendor register"})
        vendor_chunks = list(r2.get("results") or [])
        if tc:
            tc[-1]["hits"] = len(vendor_chunks)

        ctx_query = (f"Previous purchase decision for {req.get('item')} from {vname} "
                     f"cost centre {req.get('cost_centre')} amount USD {amount} outcome")
        r3 = self._call("context_search", {
            "query": ctx_query, "conversation_id": cid, "datapack_id": self.dp, "limit": 5,
            "agent_id": S.EVIDENCE_AGENT,
        }, tc, {"phase": "evidence", "label": "shared memory + conversations"})
        ctx = r3.get("results") or {}
        if tc:
            tc[-1]["hits"] = len(ctx.get("memory") or []) + len((ctx.get("conversation") or {}).get("hits") or [])

        # the context search may also surface policy/vendor chunks — merge them in
        for h in ctx.get("knowledge_base") or []:
            txt = h.get("chunk_text", "")
            if "Vendor ID:" in txt or "Vendor Register" in txt:
                vendor_chunks.append(h)
            else:
                policy_chunks.append(h)

        bundle = build_evidence(policy_chunks, vendor_chunks, ctx, vname, current_decision_id=req["id"])
        turn = agents.evidence_turn(req, bundle, [
            {"tool": "knowledgebase_search", "query": "Purchasing Policy P-1 to P-10 (all clauses)"},
            {"tool": "knowledgebase_search", "query": f"vendor register {vname} status"},
            {"tool": "context_search", "query": ctx_query},
        ])
        data = turn["data"]
        # keep the quotes in the turn's own evidence list (already in bundle['evidence'])
        dur = (time.perf_counter() - t0) * 1000
        msg_id = self._add_turn(cid, req["id"], "evidence", attempt, "ok", turn, data, tc, started, dur, tc=tc)
        state["evidence"] = data
        state["evidence"]["message_id"] = msg_id
        return state

    def _phase_policy(self, cid: str, state: dict) -> dict:
        req = state["request"]
        ev = state["evidence"]
        started = now_iso()
        t0 = time.perf_counter()
        checks = policy.evaluate_policy(req, ev.get("vendor"), state.get("prior_outcomes") or {})
        attach_refs(checks, ev.get("clause_ref") or {}, ev.get("vendor_ref"))
        turn = agents.policy_turn(req, checks)
        dur = (time.perf_counter() - t0) * 1000
        msg_id = self._add_turn(cid, req["id"], "policy", 1, "ok", turn, turn["data"], [], started, dur)
        state["policy"] = turn["data"]
        state["policy"]["message_id"] = msg_id
        return state["policy"]

    def _phase_budget(self, cid: str, state: dict) -> dict:
        req = state["request"]
        started = now_iso()
        t0 = time.perf_counter()
        cc = req.get("cost_centre")
        amount = int(req["amount_usd"])
        complete = bool(state["intake"].get("complete"))
        quarter = f'{self.ledger.meta["quarter"]} {self.ledger.meta["fiscal_year"]}'
        as_of = self.ledger.meta["as_of"]

        p10 = state["intake"]["check"]
        policy_checks = (state.get("policy") or {}).get("checks") or []

        if not complete:
            turn = agents.budget_skipped_turn(req, "the request is returned at intake (P-10).")
            data = turn["data"]
            dur = (time.perf_counter() - t0) * 1000
            msg_id = self._add_turn(cid, req["id"], "budget", 1, "ok", turn, data, [], started, dur)
            state["budget"] = data
            state["budget"]["message_id"] = msg_id
            full_checks = [p10]
            decision = agents.build_decision(req, full_checks)
            state["decision"] = decision
            return state["budget"]

        row = self.ledger.row(cc)
        remaining_before = int(row["remaining"]) if row else None
        bcheck = policy.budget_check(req, row, quarter, as_of)
        # tentatively evaluate without budget ref to learn the approved amount
        full_checks = [p10] + list(policy_checks) + [bcheck]
        decision = agents.build_decision(req, full_checks)

        commit = int(decision.get("approved_amount_usd") or 0)
        remaining_after = remaining_before
        prior_commits = self.ledger.commits_for(cc) if row else []
        if commit > 0 and row:
            self.ledger.commit(cc, commit, req["id"])
            remaining_after = int(self.ledger.row(cc)["remaining"])

        # budget evidence item gets the next free ref
        next_ref = state["evidence"].get("next_ref") or "E1"
        budget_ref = next_ref
        budget_evidence = {
            "ref": budget_ref, "kind": "budget",
            "title": f'Budget ledger · {cc} ({row["name"] if row else "unknown cost centre"}) · {quarter}',
            "quote": (f'Cost centre {cc} · {row["name"]} · {quarter} (as of {as_of}) — budget '
                      f'{policy.money(row["budget"])} · spent {policy.money(row["spent"])} · remaining before '
                      f'this decision {policy.money(remaining_before)} · committed {policy.money(commit)} · '
                      f'remaining after {policy.money(remaining_after)}') if row else f'Cost centre {cc} not found',
            "source": {"system": "budget_ledger", "code": cc, "as_of": as_of,
                       "quarter": quarter, "fiscal_year": self.ledger.meta["fiscal_year"]},
        }
        bcheck["evidence"] = [r for r in [state["evidence"].get("clause_ref", {}).get("P-8"), budget_ref] if r]
        attach_refs(full_checks, state["evidence"].get("clause_ref") or {}, state["evidence"].get("vendor_ref"),
                    extra={"P-8": [budget_ref]})
        # re-link after attach_refs (it recomputes every check's refs)
        bcheck["blocking"] = bcheck["blocking"]

        turn = agents.budget_turn(req, row, bcheck, remaining_before, remaining_after, commit,
                                  quarter, as_of, prior_commits)
        data = turn["data"]
        data["evidence"] = [budget_evidence]
        dur = (time.perf_counter() - t0) * 1000
        msg_id = self._add_turn(cid, req["id"], "budget", 1, "ok", turn, data, [], started, dur)
        state["budget"] = data
        state["budget"]["message_id"] = msg_id
        state["decision"] = decision
        return data

    def _phase_approver(self, cid: str, state: dict) -> dict:
        req = state["request"]
        started = now_iso()
        t0 = time.perf_counter()
        p10 = state["intake"]["check"]
        policy_checks = (state.get("policy") or {}).get("checks") or []
        budget = state.get("budget") or {}
        bcheck = budget.get("check")
        full_checks = [p10] + list(policy_checks) + ([bcheck] if bcheck else [])
        decision = state.get("decision") or agents.build_decision(req, full_checks)
        turn = agents.approver_turn(req, full_checks, decision, decision["short_answer"],
                                    decision["what_would_change"])
        data = turn["data"]
        data["checks_count"] = len(full_checks)
        dur = (time.perf_counter() - t0) * 1000
        msg_id = self._add_turn(cid, req["id"], "approver", 1, "ok", turn, data, [], started, dur)
        state["approver"] = data
        state["approver"]["message_id"] = msg_id
        state["full_checks"] = full_checks
        return data

    def _phase_registrar(self, cid: str, state: dict) -> dict:
        req = state["request"]
        started = now_iso()
        t0 = time.perf_counter()
        decision = state["decision"]
        full_checks = state.get("full_checks") or ([state["intake"]["check"]])
        mem_text = agents.memory_text_for(req, full_checks, decision, decision["short_answer"])
        meta = {"decision_id": req["id"], "outcome": decision["outcome"],
                "clause": decision["primary_reason"] or "none",
                "cost_centre": req.get("cost_centre"), "amount_usd": int(req["amount_usd"]),
                "vendor": agents._vname(req)}
        tc: list[dict] = []
        r = self._call("memory_add", {
            "text": mem_text, "conversation_id": cid, "agent_id": S.APPROVER_AGENT,
            "metadata": json.dumps(meta, ensure_ascii=False), "datapack_id": self.dp,
            "run_id": self.run_label,
        }, tc, {"phase": "registrar", "label": "decision memory"})
        results = (r or {}).get("results") or []
        memory_id = results[0].get("id") if results else ""
        turn = agents.registrar_turn(req, decision, memory_id, mem_text)
        dur = (time.perf_counter() - t0) * 1000
        msg_id = self._add_turn(cid, req["id"], "registrar", 1, "ok", turn, turn["data"], tc, started, dur, tc=tc)
        state["registrar"] = dict(turn["data"])
        state["registrar"]["message_id"] = msg_id
        return state["registrar"]

    # ------------------------------------------------------------------ public commands
    def run(self, decision_id: str) -> dict:
        req = self.requests[decision_id]
        tc: list[dict] = []
        cid = self._conversation_create(req, tc)
        state: dict[str, Any] = {"request": req, "prior_outcomes": dict(self.outcomes), "conversation_id": cid}

        self._phase_intake(cid, state)
        self._phase_evidence(cid, state, attempt=1)
        if state.get("failed"):
            self.conversations[decision_id] = {"conversation_id": cid, "status": "failed",
                                                "outcome": None, "updated": now_iso()}
            self._save()
            return {"decision_id": decision_id, "conversation_id": cid, "status": "failed",
                    "failed_phase": state["failed"]["phase"], "error": state["failed"]["error"]}

        if state["intake"].get("complete"):
            self._phase_policy(cid, state)
        self._phase_budget(cid, state)
        self._phase_approver(cid, state)
        self._phase_registrar(cid, state)

        outcome = state["decision"]["outcome"]
        self._finalise(cid, req, state["decision"])
        return {"decision_id": decision_id, "conversation_id": cid, "status": "complete",
                "outcome": outcome, "primary_reason": state["decision"]["primary_reason"],
                "approved_amount_usd": state["decision"]["approved_amount_usd"],
                "memory_id": state["registrar"].get("memory_id")}

    def resume(self, decision_id: str) -> dict:
        info = self.conversations.get(decision_id) or {}
        cid = info.get("conversation_id")
        if not cid:
            raise RuntimeError(f"no conversation recorded for {decision_id}")
        conv = self._conversation_get(cid)
        msgs = conv.get("messages") or []
        if not any(((m.get("metadata") or {}).get("status") == "failed") for m in msgs):
            for _ in range(3):  # turns are written in the background; wait for the failed turn
                time.sleep(3)
                conv = self._conversation_get(cid)
                msgs = conv.get("messages") or []
                if any(((m.get("metadata") or {}).get("status") == "failed") for m in msgs):
                    break
        state: dict[str, Any] = {"request": self.requests[decision_id], "prior_outcomes": dict(self.outcomes),
                                 "conversation_id": cid}
        failed_md = None
        for m in msgs:
            md = m.get("metadata") or {}
            phase, data, status = md.get("phase"), md.get("data") or {}, md.get("status")
            if status == "failed" and data.get("checkpoint"):
                failed_md = md
            elif phase == "intake" and status == "ok":
                state["intake"] = data
            elif phase == "evidence" and status == "ok":
                state["evidence"] = data
            elif phase == "policy" and status == "ok":
                state["policy"] = data
            elif phase == "budget" and status == "ok":
                state["budget"] = data
                if data.get("check"):
                    state["decision"] = None
            elif phase == "approver" and status == "ok":
                state["approver"] = data
            elif phase == "registrar" and status == "ok":
                state["registrar"] = data
        if not failed_md:
            return {"decision_id": decision_id, "status": "nothing_to_resume",
                    "message": "no failed checkpoint found in the trace"}
        attempt = int(failed_md["attempt"]) + 1
        self._run_evidence(cid, state, attempt=attempt)
        if state["intake"].get("complete"):
            self._phase_policy(cid, state)
        self._phase_budget(cid, state)
        self._phase_approver(cid, state)
        self._phase_registrar(cid, state)
        outcome = state["decision"]["outcome"]
        self._finalise(cid, self.requests[decision_id], state["decision"])
        return {"decision_id": decision_id, "conversation_id": cid, "status": "resumed",
                "outcome": outcome, "primary_reason": state["decision"]["primary_reason"],
                "approved_amount_usd": state["decision"]["approved_amount_usd"],
                "memory_id": state["registrar"].get("memory_id"), "attempt": attempt}

    def _finalise(self, cid: str, req: dict, decision: dict) -> None:
        self.outcomes[req["id"]] = decision["outcome"]
        self.conversations[req["id"]] = {"conversation_id": cid, "status": "complete",
                                          "outcome": decision["outcome"], "updated": now_iso()}
        self._call("conversation_update", {
            "conversation_id": cid, "agent_id": S.OWNER_AGENT, "datapack_id": self.dp,
            "metadata": json.dumps({"kind": "sightline.decision", "decision_id": req["id"],
                                    "outcome": decision["outcome"],
                                    "primary_reason": decision["primary_reason"],
                                    "approved_amount_usd": decision["approved_amount_usd"]},
                                   ensure_ascii=False),
        })
        self._save()
