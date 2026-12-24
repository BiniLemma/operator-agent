"""Registries: the owner, the products and the agents are records checked against JSON schemas.

Adding a product, changing a rule or adding a specialist agent is a change to a file in registry/, checked here.
Nothing in the code names a product, a price or a rule's text.
"""
from __future__ import annotations

import copy
import json
import pathlib
from dataclasses import dataclass, field

import jsonschema
import yaml

ROOT = pathlib.Path(__file__).resolve().parent.parent
REG = ROOT / "registry"


class RegistryError(ValueError):
    pass


def _schema(name: str) -> dict:
    return json.loads((REG / "schemas" / f"{name}.schema.json").read_text(encoding="utf-8"))


def validate(kind: str, record: dict) -> None:
    try:
        jsonschema.validate(record, _schema(kind))
    except jsonschema.ValidationError as e:
        where = "/".join(str(p) for p in e.absolute_path) or "(record)"
        raise RegistryError(f"{kind} {record.get('id', '?')}: {where}: {e.message}") from None


def _load_yaml(path: pathlib.Path) -> dict:
    return yaml.safe_load(path.read_text(encoding="utf-8"))


@dataclass
class Registry:
    owner: dict
    products: dict[str, dict]
    agents: dict[str, dict]
    history: list[dict] = field(default_factory=list)   # every change made while running: (kind, id, from, to, at)

    # ------------------------------------------------------------------ loading
    @classmethod
    def load(cls, root: pathlib.Path = REG) -> "Registry":
        owner = _load_yaml(root / "owner.yaml")
        validate("owner", owner)
        products = {}
        for p in sorted((root / "products").glob("*.yaml")):
            rec = _load_yaml(p)
            validate("product", rec)
            cls._check_product(rec)
            products[rec["id"]] = rec
        agents = {}
        for p in sorted((root / "agents").glob("*.yaml")):
            rec = _load_yaml(p)
            validate("agent", rec)
            agents[rec["id"]] = rec
        rule_ids = {r["id"] for r in owner["rules"]}
        for a in agents.values():
            missing = set(a.get("rules_in_scope", [])) - rule_ids
            if missing:
                raise RegistryError(f"agent {a['id']}: rules_in_scope names unknown rules {sorted(missing)}")
            budget = sum(s["budget_tokens"] for s in a["context_recipe"]["sources"])
            if budget > a["context_recipe"]["budget_tokens"]:
                raise RegistryError(f"agent {a['id']}: source budgets ({budget}) exceed the recipe budget")
        if not any(a["role"] == "lead" for a in agents.values()):
            raise RegistryError("no lead agent registered")
        return cls(owner=owner, products=products, agents=agents)

    @staticmethod
    def _check_product(rec: dict) -> None:
        claim_ids = {c["id"] for c in rec["claims"]}
        for a in rec["answers"]:
            unknown = set(a["claims"]) - claim_ids
            if unknown:
                raise RegistryError(f"product {rec['id']}: answer {a['id']} cites unknown claims {sorted(unknown)}")
        kinds = {t["kind"] for t in rec["templates"] if t["approved"]}
        if "first" not in kinds:
            raise RegistryError(f"product {rec['id']}: no approved first-message template")

    # ------------------------------------------------------------------ reading (one source of truth)
    def product(self, pid: str) -> dict:
        return self.products[pid]

    def rule(self, rid: str) -> dict:
        for r in self.owner["rules"]:
            if r["id"] == rid:
                return r
        raise KeyError(rid)

    def rule_param(self, rid: str, key: str, default=None):
        return (self.rule(rid).get("params") or {}).get(key, default)

    def tier(self, action: str) -> str:
        return self.owner["policy"].get(action, "wait")      # unknown actions wait for the owner

    def claim(self, cid: str) -> dict:
        pid = cid.split(":")[0]
        for c in self.products[pid]["claims"]:
            if c["id"] == cid:
                return c
        raise KeyError(cid)

    def template(self, pid: str, kind: str, n: int = 1) -> dict | None:
        ts = [t for t in self.products[pid]["templates"] if t["kind"] == kind and t["approved"]]
        if not ts:
            return None
        return ts[min(n, len(ts)) - 1]

    def price_view(self, pid: str) -> dict:
        p = self.products[pid]["price"]
        out = {"unit_price": f"${p['amount']:,.0f} {p['unit']}", "currency": p["currency"], "amount": p["amount"],
               "version": self.products[pid]["version"]}
        if p.get("pilot"):
            out["pilot_price"] = f"${p['pilot']['amount']:,.0f}"
            out["pilot_changes"] = p["pilot"]["changes"]
            out["pilot_amount"] = p["pilot"]["amount"]
        return out

    # ------------------------------------------------------------------ changes are entry changes
    def change_product(self, pid: str, patch: dict, at: str, by: str, reason: str) -> dict:
        """Apply an owner change to a product entry: new version, schema-checked, kept in history."""
        old = self.products[pid]
        new = copy.deepcopy(old)
        _deep_merge(new, patch)
        major, minor, _ = (int(x) for x in old["version"].split("."))
        new["version"] = f"{major}.{minor + 1}.0"
        validate("product", new)
        self._check_product(new)
        self.products[pid] = new
        self.history.append({"kind": "product", "id": pid, "from": old["version"], "to": new["version"], "at": at,
                             "by": by, "reason": reason, "patch": patch})
        return new

    def change_rule(self, rid: str, patch: dict, at: str, by: str, reason: str) -> dict:
        new_owner = copy.deepcopy(self.owner)
        for r in new_owner["rules"]:
            if r["id"] == rid:
                _deep_merge(r, patch)
                r["since"] = at
        major, minor, _ = (int(x) for x in self.owner["version"].split("."))
        new_owner["version"] = f"{major}.{minor + 1}.0"
        validate("owner", new_owner)
        old_v = self.owner["version"]
        self.owner = new_owner
        self.history.append({"kind": "rule", "id": rid, "from": old_v, "to": new_owner["version"], "at": at, "by": by,
                             "reason": reason, "patch": patch})
        return self.rule(rid)

    def replace_template(self, pid: str, tid: str, text: str, at: str, by: str) -> None:
        tpls = copy.deepcopy(self.products[pid]["templates"])
        for t in tpls:
            if t["id"] == tid:
                t["text"] = text
                t["edited_by_owner"] = at
        self.change_product(pid, {"templates": tpls}, at, by, f"owner edited template {tid}")

    def add_template(self, pid: str, tpl: dict, at: str, by: str) -> None:
        tpls = copy.deepcopy(self.products[pid]["templates"]) + [tpl]
        self.change_product(pid, {"templates": tpls}, at, by, f"owner approved template {tpl['id']}")


def _deep_merge(dst: dict, patch: dict) -> None:
    for k, v in patch.items():
        if isinstance(v, dict) and isinstance(dst.get(k), dict):
            _deep_merge(dst[k], v)
        else:
            dst[k] = v
