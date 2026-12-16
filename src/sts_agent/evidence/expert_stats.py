"""Read-only reference evidence from Spire Codex: the game's catalogs and how fights and routes cost HP.

What is read: the act, encounter, monster, card, relic and power catalogs (elite and boss threats against
the observed deck, what an upgrade changes, what an ancient's relic does), how community runs fared in a
boss fight, and the indexed runs of the highest-rated players for the map's HP-risk model and route
projections. What is not read any more: what players picked. No card pick, buy or upgrade rates, no event
choice shares, no relic take rates, no community deck advice and no "builds" are fetched or shown; the
guide to what a card is worth is the best players' tier lists (``expert_grades``, ``card_strength``).
Missing or failed data stays unknown. No game actions.
"""
from __future__ import annotations

import hashlib
import http.client
import json
import math
import os
import re
import sqlite3
import tempfile
import time
import urllib.error
import urllib.parse
import urllib.request
from dataclasses import dataclass
from datetime import datetime, timezone
from email.utils import parsedate_to_datetime
from pathlib import Path

from ..config import ExpertStatsConfig
from ..game import modes
from . import card_strength, expert_grades

API_ROOT = "https://spire-codex.com"
MAX_RESPONSE_BYTES = 4 * 1024 * 1024
LIST_CATALOGS = {"/api/acts", "/api/encounters", "/api/cards", "/api/monsters", "/api/powers", "/api/relics"}  # wrapped as {"items": [...]}


class StatsUnavailable(Exception):
    pass


def _count(value):
    return value if type(value) is int and value >= 0 else None


def _deck_ids(deck):
    if not isinstance(deck, list):
        return None
    ids = []
    for card in deck:
        if not isinstance(card, dict):
            return None
        card_id = _id(card.get("id"))
        count = _count(card.get("count", 1))
        if not card_id or not count:
            return None
        ids.extend([card_id] * count)
    return ids


def _id(value):
    if not isinstance(value, str):
        return None
    value = value.strip().upper()
    value = re.sub(r"^(?:CARD|RELIC|POTION|EVENT|CHARACTER)\.", "", value)
    return value if re.fullmatch(r"[A-Z][A-Z0-9_]{0,119}", value) else None


def _title(value):
    return " ".join(re.sub(r"\[[^\]]*\]|<[^>]*>", "", value or "").split()).casefold()


def _character(value):
    # STS2MCP exposes English display names (e.g. "The Ironclad") on some builds.
    if isinstance(value, str) and value.strip().upper().startswith("THE "):
        value = value.strip()[4:]
    return _id(value)


def _iso(stamp):
    return datetime.fromtimestamp(stamp, timezone.utc).isoformat()


@dataclass
class CachedResponse:
    data: dict
    fetched_at: float
    cache: str

    def provenance(self):
        return {"fetched_at": _iso(self.fetched_at), "cache": self.cache}


class SpireCodexClient:
    """Bounded GETs with memory/disk caching; errors never become zero counts.

    Expired data is not served. Negative results are briefly cached in memory;
    a 429 delays all further requests without sleeping during a game decision.
    Credentials are read from the environment and never stored in the cache.
    """

    def __init__(self, config: ExpertStatsConfig, *, opener=urllib.request.urlopen,
                 clock=time.monotonic, wall_clock=time.time):
        self.config, self.opener = config, opener
        self.clock, self.wall_clock = clock, wall_clock
        self.memory: dict[str, CachedResponse] = {}
        self.failures: dict[str, tuple[float, str]] = {}
        self.backoff_until = 0.0

    def get(self, path: str, params: dict, *, deadline: float) -> CachedResponse:
        return self._request(path, params, deadline=deadline)

    def post(self, path: str, body: dict, *, deadline: float) -> CachedResponse:
        # draft-advice is a read-only calculation despite its HTTP method.
        if path != "/api/draft-advice":
            raise StatsUnavailable("unsupported_statistics_post")
        return self._request(path, {}, body=body, deadline=deadline)

    def _request(self, path: str, params: dict, *, deadline: float, body: dict | None = None) -> CachedResponse:
        query = urllib.parse.urlencode(sorted((k, v) for k, v in params.items() if v is not None))
        url = API_ROOT + path + ("?" + query if query else "")
        payload = json.dumps(body, sort_keys=True, separators=(",", ":")).encode() if body is not None else None
        key = hashlib.sha256(url.encode() + (b"\nPOST\n" + payload if payload is not None else b"")).hexdigest()
        cache_path = Path(self.config.cache_dir) / (key + ".json")
        now = self.wall_clock()
        failure = self.failures.get(key)
        if failure and now < failure[0]:
            raise StatsUnavailable(failure[1])
        cached = self.memory.get(key)
        if cached is None:
            try:
                if cache_path.stat().st_size <= MAX_RESPONSE_BYTES:
                    envelope = json.loads(cache_path.read_text(encoding="utf-8"))
                    if not isinstance(envelope, dict):
                        raise ValueError("invalid cache envelope")
                    stamp = envelope["fetched_at"]
                    if (envelope.get("url") == url and isinstance(envelope["data"], dict)
                            and type(stamp) in (int, float) and math.isfinite(stamp)):
                        cached = CachedResponse(envelope["data"], stamp, "disk")
            except (OSError, ValueError, KeyError, TypeError):
                pass
        if cached and 0 <= now - cached.fetched_at < self.config.cache_ttl_s:
            self.memory[key] = cached
            return CachedResponse(cached.data, cached.fetched_at, "memory" if cached.cache != "disk" else "disk")
        remaining = deadline - self.clock()
        if remaining <= 0:
            raise StatsUnavailable("fetch_budget_exhausted")
        if now < self.backoff_until:
            raise StatsUnavailable("rate_limited")
        headers = {"User-Agent": "STS-Agent/0.1 (Spire Codex public statistics)", "Accept": "application/json"}
        api_key = os.environ.get("SPIRE_CODEX_API_KEY", "").strip()
        if api_key:
            headers["X-API-Key"] = api_key
        try:
            if payload is not None:
                headers["Content-Type"] = "application/json"
            with self.opener(urllib.request.Request(url, data=payload, headers=headers),
                             timeout=min(self.config.request_timeout_s, remaining)) as response:
                raw = response.read(MAX_RESPONSE_BYTES + 1)
            if len(raw) > MAX_RESPONSE_BYTES:
                raise ValueError("oversize response")
            data = json.loads(raw)
            if path in LIST_CATALOGS and isinstance(data, list):
                data = {"items": data}
            if not isinstance(data, dict):
                raise ValueError("expected object")
            result = CachedResponse(data, self.wall_clock(), "network")
        except urllib.error.HTTPError as exc:
            reason = f"http_{exc.code}"
            delay = 60.0
            if exc.code == 429:
                retry = exc.headers.get("Retry-After", "60") if exc.headers else "60"
                try:
                    delay = max(1.0, float(retry))
                    if not math.isfinite(delay):
                        delay = 60.0
                except ValueError:
                    try:
                        delay = max(1.0, parsedate_to_datetime(retry).timestamp() - now)
                    except (ValueError, TypeError, OverflowError):
                        delay = 60.0
                self.backoff_until = now + delay
            self.failures[key] = (now + delay, reason)
            raise StatsUnavailable(reason) from None
        except (OSError, ValueError, urllib.error.URLError, http.client.HTTPException):
            self.failures[key] = (now + 60.0, "request_failed")
            raise StatsUnavailable("request_failed") from None
        self.memory[key] = result
        # Cache failure must not discard a usable public API response.
        temporary = None
        try:
            cache_path.parent.mkdir(parents=True, exist_ok=True)
            with tempfile.NamedTemporaryFile(mode="w", encoding="utf-8", dir=cache_path.parent,
                                             suffix=".tmp", delete=False) as stream:
                temporary = Path(stream.name)
                json.dump({"url": url, "fetched_at": result.fetched_at, "data": result.data}, stream,
                          ensure_ascii=False, allow_nan=False)
            os.replace(temporary, cache_path)
        except (OSError, ValueError):
            pass
        finally:
            if temporary is not None:
                try:
                    temporary.unlink(missing_ok=True)
                except OSError:
                    pass
        return result


def select_cohort(board: dict, character: str, *, size: int, min_runs: int) -> list[dict]:
    """Rank eligible returned accounts by this character's Elo, not overall Elo."""
    if not isinstance(board.get("players"), list):
        raise StatsUnavailable("invalid_leaderboard")
    eligible = {}
    for player in board["players"]:
        if not isinstance(player, dict):
            continue
        username = player.get("username")
        splits = player.get("by_character")
        if not isinstance(username, str) or not username.strip() or not isinstance(splits, dict):
            continue
        stats = next((v for k, v in splits.items() if _id(k) == character), None)
        if not isinstance(stats, dict):
            continue
        runs, elo = _count(stats.get("runs")), stats.get("elo")
        if runs is None or runs < min_runs or type(elo) not in (int, float) or not math.isfinite(elo):
            continue
        eligible[username.casefold()] = {"username": username, "character_elo": elo,
                                         "character_rated_runs": runs}
    return sorted(eligible.values(), key=lambda p: (-p["character_elo"], -p["character_rated_runs"],
                                                   p["username"].casefold()))[:size]


class ExpertDecisionStats:
    def __init__(self, config: ExpertStatsConfig, *, game_build: str | None = None,
                 client=None, clock=time.monotonic):
        for name, low, high in (("cohort_size", 1, 20), ("min_character_runs", 1, 1000)):
            value = getattr(config, name)
            if type(value) is not int or not low <= value <= high:
                raise ValueError(f"expert_stats.{name} must be an integer in {low}..{high}")
        for name in ("cache_ttl_s", "request_timeout_s", "max_fetch_s"):
            value = getattr(config, name)
            if type(value) not in (int, float) or not math.isfinite(value) or value <= 0:
                raise ValueError(f"expert_stats.{name} must be positive and finite")
        if config.ascension is not None and (type(config.ascension) is not int or not 0 <= config.ascension <= 10):
            raise ValueError("expert_stats.ascension must be 0..10 or omitted for the observed difficulty")
        for name, low, high in (("history_runs_per_player", 1, 10000), ("history_new_runs_per_decision", 1, 20),
                               ("min_context_samples", 1, 10000)):
            value = getattr(config, name)
            if type(value) is not int or not low <= value <= high:
                raise ValueError(f"expert_stats.{name} must be an integer in {low}..{high}")
        self.config, self.game_build, self.clock = config, game_build, clock
        self.client = client or SpireCodexClient(config, clock=clock)
        from .spire_history import RunHistoryIndex
        self.history = RunHistoryIndex(config)
        self._act_ids: dict = {}   # (character, act number) -> act ID resolved on a map screen
        self.last_route_model: dict | None = None   # act, risk model and route profile of the latest map screen

    def for_view(self, view, *, budget_s: float | None = None, route_state: dict | None = None,
                 act_boss: dict | None = None) -> dict | None:
        """Advisory evidence only: unexpected external data never stops a run.

        ``act_boss`` is the coordinator's act-boss fact (boss names, reference monsters and
        rule-based deck demands); card and shop screens compare it with the deck and the offers.
        """
        try:
            return self._for_view(view, budget_s=budget_s, route_state=route_state, act_boss=act_boss)
        except Exception as exc:
            return {"tool": "get_expert_decision_stats", "schema_version": 2, "source": API_ROOT,
                    "status": "unavailable", "reason": "internal_error:" + type(exc).__name__}

    def _for_view(self, view, *, budget_s: float | None = None, route_state: dict | None = None,
                  act_boss: dict | None = None) -> dict | None:
        budget = min(self.config.max_fetch_s, max(0, budget_s) if budget_s is not None else self.config.max_fetch_s)
        deadline = self.clock() + budget
        if view.kind == "map":
            support = (self._route_view(view, deadline=deadline, route_state=route_state)
                       if self.config.enabled and self.config.history_enabled else None)
            from ..decision.models import is_rest_destination
            if self.config.enabled and any(is_rest_destination(c) for c in view.candidates):
                support = support or {"tool": "get_expert_decision_stats", "schema_version": 2,
                                      "source": API_ROOT, "status": "unavailable", "options": []}
                self._add_upgrade_evidence(view, support, deadline=deadline)
            return support
        if (view.kind == "event" and (view.facts.get("screen_details") or {}).get("is_ancient") is True
                and self.config.ancient_advisor_enabled):
            if not self.config.enabled:
                return None
            support = self._ancient_view(view, deadline=deadline, route_state=route_state,
                                         route_reserve_s=budget / 2)
            self._add_upgrade_evidence(view, support, deadline=deadline)
            return support
        if self.config.enabled and (view.kind == "rest_site" or
                                    (view.kind == "card_select" and not view.facts.get("combat_context"))):
            support = {"tool": "get_expert_decision_stats", "schema_version": 2,
                       "source": API_ROOT, "status": "unavailable", "options": []}
            self._add_upgrade_evidence(view, support, deadline=deadline)
            support["status"] = support["upgrade_priority"]["status"]
            return support
        if not self.config.enabled or not self.config.elite_readiness_enabled or view.kind not in ("card_reward", "shop"):
            return None     # events, relic picks and the rest: no statistics of what players chose are read
        offered = [_id(c["details"].get("id") if c["kind"] == "select_card_reward" else c["details"].get("card_id"))
                   for c in view.candidates if c["kind"] in ("select_card_reward", "shop_purchase")]
        offered = [o for o in offered if o]
        support = {"tool": "get_deck_readiness", "schema_version": 3, "source": API_ROOT, "status": "unavailable",
                   "label": "THIS ACT'S BOSS AND THE ELITES VS. YOUR OBSERVED DECK; rule-based, not instructions"}
        if self.config.boss_readiness_enabled and (act_boss or {}).get("bosses"):
            # Before the elite pools: one request per boss, so a cold cache cannot starve it of budget.
            support["boss_readiness"] = self._boss_readiness(view, act_boss, deadline=deadline, offered=offered)
        support["elite_readiness"] = self._readiness_for_view(view, None, deadline=deadline, offered=offered)
        statuses = [support[k]["status"] for k in ("boss_readiness", "elite_readiness") if k in support]
        support["status"] = ("available" if all(s == "available" for s in statuses) else
                             "partial" if any(s != "unavailable" for s in statuses) else "unavailable")
        return support

    def _add_upgrade_evidence(self, view, support, *, deadline):
        """What an upgrade would change for each card it can go to, with the owner's and the best players' notes."""
        from .upgrade_priority import build_upgrade_evidence
        character = _character((view.facts.get("run") or {}).get("character"))
        evidence = build_upgrade_evidence(view)
        for card in evidence["cards"]:
            if card.get("upgraded") is True:
                continue
            note = card_strength.upgrade_note(character, card.get("id"))
            if note:
                card["owner_note"] = note
            hint = expert_grades.upgrade_hint(character, card.get("id")) if expert_grades.active() else None
            if hint:
                card["expert_note"] = hint
        self._add_upgrade_effects(evidence, deadline=deadline)
        if any(c.get("upgrade_effect") or c.get("owner_note") or c.get("expert_note") for c in evidence["cards"]):
            evidence["status"] = "available"
        support["upgrade_priority"] = evidence

    def _add_upgrade_effects(self, evidence, *, deadline):
        """What upgrading each not-yet-upgraded card changes, from the card catalog.

        The game shows an upgraded card only after it is picked on the grid, so without this the
        smith card is chosen blind (observed: a 3-cost Power upgraded for a cost cut it does not get)."""
        try:
            items = self.client.get("/api/cards", {"lang": self.config.lang}, deadline=deadline).data.get("items")
        except Exception as exc:   # advisory: a catalog problem never costs the rest of the evidence
            evidence["upgrade_effects"] = {"status": "unavailable",
                                           "reason": str(exc) if isinstance(exc, StatsUnavailable) else type(exc).__name__}
            return
        catalog = {_id(x["id"]): x for x in items or [] if isinstance(x, dict) and _id(x.get("id"))}
        found = 0
        for card in evidence["cards"]:
            entry = catalog.get(card.get("id"))
            change = entry.get("upgrade") if entry else None
            if card.get("upgraded") is True or not isinstance(change, dict) or not change:
                continue
            numbers = {k: v for k, v in change.items() if k not in ("cost", "description_changed")}
            effect = {"changes": numbers} if numbers else {}
            if "cost" in change:
                effect["cost"] = f"{entry.get('cost')} -> {change['cost']}"
                effect["kind"] = "cost_reduction"   # named, because it was read past as "cheap" (Stampede, 2 -> 1)
            after = entry.get("upgrade_description")
            if change.get("description_changed") and isinstance(after, str):
                effect["text_after"] = re.sub(r"\[/?[A-Za-z_]+(?:[=:][^\]]*)?\]", "", after).replace("\n", " ")[:300]
            card["upgrade_effect"] = effect
            found += 1
        evidence["upgrade_effects"] = {
            "status": "available" if found else "unavailable",
            "source": API_ROOT + "/api/cards",
            "note": "Catalog of the newest game build: the kind and size of each change is reliable, absolute "
                    "numbers may differ from the card text of the build being played."}

    @staticmethod
    def _scope(character, ascension, version):
        # Also the history sync cursor key: keep identical for every caller.
        return {"character": character, "ascension": ascension, "version": version, "players": 1,
                "game_mode": "all (profile API has no mode filter)", "floor_conditioned": False,
                "deck_conditioned": False}

    def _cohort(self, character, record, *, deadline):
        board = self.client.get("/api/leaderboards/elo", {"limit": 100, "min_runs": self.config.min_character_runs},
                                deadline=deadline)
        record.update({"leaderboard_computed_at": board.data.get("computed_at"),
                       "leaderboard_fetch": board.provenance()})
        return select_cohort(board.data, character, size=self.config.cohort_size,
                             min_runs=self.config.min_character_runs)

    def _run_scope(self, run):
        character = _character(run.get("character"))
        ascension = self.config.ascension if self.config.ascension is not None else run.get("ascension")
        version = self.game_build if self.config.match_version else None
        return character, ascension, version

    def _catalogs(self, deadline):
        acts = self.client.get("/api/acts", {"lang": self.config.lang}, deadline=deadline).data.get("items")
        if not isinstance(acts, list):
            raise StatsUnavailable("invalid_act_catalog")
        encounters = self.client.get("/api/encounters", {"lang": self.config.lang}, deadline=deadline).data.get("items")
        if not isinstance(encounters, list):
            raise StatsUnavailable("invalid_encounter_catalog")
        acts = [a for a in acts if isinstance(a, dict) and _id(a.get("id")) and isinstance(a.get("bosses"), list)]
        return acts, {_id(e["id"]): e for e in encounters if isinstance(e, dict) and _id(e.get("id"))}

    def resolve_act(self, act, boss_names, *, deadline, boss_ids=()):
        """Act ID from visible boss encounter IDs, else boss names (exact, case-insensitive),
        else a unique variant for the 1-based act number. Returns (act_id, method, candidates)."""
        acts, encounters = self._catalogs(deadline)
        ids = {_id(b) for b in boss_ids if _id(b)}
        by_id = [a for a in acts if ids & {_id(b) for b in a["bosses"]}]
        if len(by_id) == 1:
            return _id(by_id[0]["id"]), "visible_boss_id", [_id(by_id[0]["id"])]
        wanted = {_title(n) for n in boss_names if isinstance(n, str) and n.strip()}
        if wanted:
            names = {}
            for eid, e in encounters.items():
                monsters = [m.get("name") for m in e.get("monsters") or [] if isinstance(m, dict)]
                names[eid] = {_title(x) for x in [e.get("name"), *monsters] if isinstance(x, str)}
            matched = [a for a in acts if any(wanted & names.get(_id(b), set()) for b in a["bosses"])]
            if len(matched) == 1:
                return _id(matched[0]["id"]), "visible_boss_name", [_id(a["id"]) for a in matched]
            if len(matched) > 1:
                return None, "ambiguous_boss_name", [_id(a["id"]) for a in matched]
        same_index = [a for a in acts if type(act) is int and a.get("index") == act - 1]
        if len(same_index) == 1:
            return _id(same_index[0]["id"]), "single_variant_for_act_number", [_id(same_index[0]["id"])]
        return None, "act_variant_unresolved", [_id(a["id"]) for a in same_index]

    def _combat_catalogs(self, deadline):
        out = []
        for path in ("/api/cards", "/api/monsters", "/api/powers"):
            items = self.client.get(path, {"lang": self.config.lang}, deadline=deadline).data.get("items")
            if not isinstance(items, list):
                raise StatsUnavailable("invalid_catalog:" + path)
            out.append({_id(x["id"]): x for x in items if isinstance(x, dict) and _id(x.get("id"))})
        return out

    def _readiness_for_view(self, view, act_id, *, deadline, offered=None):
        """Elite threats of this act and later acts vs. the observed deck (Spire Codex data only)."""
        from .elite_readiness import deck_coverage, gaps, offered_fit, pool_gap_share, threat_profile
        run, player = view.facts.get("run") or {}, view.facts.get("player") or {}
        character, ascension, _ = self._run_scope(run)
        result = {"tool": "get_elite_readiness", "source": API_ROOT, "status": "unavailable",
                  "label": "ELITE FACTS FROM THE GAME CATALOG VS. YOUR OBSERVED DECK; rule-based gaps, not instructions",
                  "rules": {"aoe": "multiple enemies or summons, and no AllEnemies attack in the deck",
                            "block": f"largest attack turn >= {self.config.elite_block_attack_pct:g}% of max HP or the "
                                     "elite gains Strength, and no non-starter block card in the deck",
                            "damage_or_scaling": "no non-starter attack and no Power card in the deck"},
                  "limitations": ["Card coverage uses catalog fields (target, damage, block, type), not rules text; "
                                  "relics, potions, enchantments and card synergies are not counted.",
                                  "Which elite appears behind an elite node is unknown; the act's whole pool is shown."]}
        try:
            act_id = act_id or self._act_ids.get((character, run.get("act")))
            if act_id is None:
                act_id, method, _ = self.resolve_act(run.get("act"), [], deadline=deadline)
                if act_id is None:
                    result["reason"] = method
                    return result
            acts, encounters = self._catalogs(deadline)
            cards, monsters, powers = self._combat_catalogs(deadline)
        except StatsUnavailable as exc:
            result["reason"] = str(exc)
            return result
        current = next((a for a in acts if _id(a["id"]) == act_id), None)
        if current is None or type(ascension) is not int:
            result["reason"] = "act_or_ascension_unknown"
            return result
        deck = view.facts.get("deck")
        coverage = deck_coverage(deck, cards) if isinstance(deck, list) else None
        later = sorted((a for a in acts if type(a.get("index")) is int and type(current.get("index")) is int
                        and a["index"] > current["index"]), key=lambda a: a["index"])
        pools = []
        for act, relation in [(current, "current")] + [(a, "later") for a in later]:
            elites = []
            for eid in act.get("encounters") or []:
                enc = encounters.get(_id(eid))
                if not enc or str(enc.get("room_type", "")).lower() != "elite":
                    continue
                threat = threat_profile(enc, monsters, powers, ascension)
                threat["gaps"] = gaps(threat, coverage, max_hp=player.get("max_hp"),
                                      block_attack_pct=self.config.elite_block_attack_pct)
                elites.append(threat)
            pool = {"act_id": _id(act["id"]), "relation": relation, "elites": elites}
            pool["elite_gap_share"] = pool_gap_share(pool)
            pools.append(pool)
        result.update({"status": "available" if coverage is not None else "partial",
                       "deck_status": "observed" if coverage is not None else
                       "unknown: the permanent deck needs the patched mod (tools/patch_mod_preview.py); gaps not evaluated",
                       "deck_coverage": coverage, "pools": pools})
        if offered:
            result["offered_cards"] = offered_fit(offered, cards, pools)
        return result

    def _boss_fight_stats(self, encounter_id, character, version, *, deadline):
        """How community runs fared in one boss fight (/api/runs/encounter-stats), for this character and all."""
        params = {"encounter": encounter_id, "room_type": "boss", "bracket": self.config.encounter_stats_bracket,
                  "build_id": version, "limit": 200}
        try:
            try:
                response = self.client.get("/api/runs/encounter-stats", params, deadline=deadline)
            except StatsUnavailable:
                if version is None:
                    raise
                version = None   # the site no longer serves that build: fall back to all builds, and say so
                response = self.client.get("/api/runs/encounter-stats", {**params, "build_id": None}, deadline=deadline)
        except StatsUnavailable as exc:
            return {"status": "unavailable", "reason": str(exc)}
        row = next((r for r in response.data.get("encounters") or []
                    if isinstance(r, dict) and _id(r.get("encounter_id")) == encounter_id), None)

        def summary(r):
            total = _count(r.get("total")) if isinstance(r, dict) else None
            if not total:
                return None
            fatal = _count(r.get("fatal")) or 0
            return {"fights": total, "death_rate_pct": round(fatal / total * 100, 1),
                    "avg_hp_lost": r.get("avg_damage"), "avg_turns": r.get("avg_turns")}
        if row is None or summary(row) is None:
            return {"status": "unavailable", "reason": "no_stats_for_encounter"}
        mine = next((c for c in row.get("characters") or [] if isinstance(c, dict)
                     and _character(c.get("character")) == character), None)
        return {"status": "available", "your_character": summary(mine), "all_characters": summary(row),
                "scope": {"character": character, "bracket": self.config.encounter_stats_bracket, "build_id": version,
                          "note": "community runs that reached this fight; every ascension and deck pooled"},
                **response.provenance()}

    def _boss_readiness(self, view, act_boss, *, deadline, offered=None):
        """This act's boss vs. the observed deck: rule-based demands and how the fight usually goes."""
        from .boss_demands import coverage, offered_answers
        character, _, version = self._run_scope(view.facts.get("run") or {})
        result = {"tool": "get_boss_readiness", "source": API_ROOT, "status": "unavailable",
                  "label": "THIS ACT'S BOSS VS. YOUR OBSERVED DECK; rule-based demands and how the fight usually "
                           "goes, not instructions",
                  "limitations": ["demands repeat current_facts.act_boss deck_demands by need; deck_cards come from "
                                  "catalog fields (target, hit count, the card's own Exhaust wording), so relics, "
                                  "potions, enchantments and card synergies are not counted.",
                                  "fight_stats pools community runs of every ascension and deck: it says how long "
                                  "and costly the fight usually is, not how this deck will fare."]}
        try:
            cards = self._combat_catalogs(deadline)[0]
        except StatsUnavailable as exc:
            cards, result["card_catalog"] = None, {"status": "unavailable", "reason": str(exc)}
        deck = view.facts.get("deck") if isinstance(view.facts.get("deck"), list) else None
        bosses = []
        for b in act_boss["bosses"]:
            eid = _id(b.get("id"))
            row = {"id": b.get("id"), "name": b.get("name"),
                   "demands": coverage(b.get("deck_demands"), deck, cards, character=character)
                   if cards is not None else None}
            if eid:
                row["fight_stats"] = self._boss_fight_stats(eid, character, version, deadline=deadline)
            bosses.append(row)
        result["bosses"] = bosses
        usable = [b for b in bosses if b["demands"] is not None
                  or (b.get("fight_stats") or {}).get("status") == "available"]
        result["status"] = "available" if usable and len(usable) == len(bosses) and deck is not None else (
            "partial" if usable else "unavailable")
        if deck is None:
            result["deck_status"] = "unknown: demands are not compared with the deck"
        if offered and cards is not None:
            result["offered_cards"] = offered_answers(offered, cards, bosses, character=character)
        return result

    def _ancient_view(self, view, *, deadline, route_state=None, route_reserve_s=0.0):
        """Ancient offers vs. the observed deck and state, and this act's map projected from each option.

        ``route_reserve_s`` is fetch time kept for the act's routes after ``deadline`` has passed."""
        from .ancient_advisor import deck_facts, labels, relic_effects, state_comparison
        from .route_profile import build_route_profile
        run, player = view.facts.get("run") or {}, view.facts.get("player") or {}
        details = view.facts.get("screen_details") or {}
        character, ascension, version = self._run_scope(run)
        ancient_id = _id(details.get("event_id"))
        support = {
            "tool": "get_ancient_offer_evidence", "schema_version": 1, "source": API_ROOT, "status": "unavailable",
            "label": "WHAT EACH ANCIENT RELIC DOES, COMPARED WITH YOUR DECK, STATE AND THIS ACT'S MAP; not instructions",
            "scope": {"character": character, "ascension": ascension, "version": version, "ancient_id": ancient_id,
                      "act": run.get("act")},
            "limitations": ["Effects are text-derived tags from the relic catalog; read each relic's full text.",
                            "route_outlook re-projects the act map from each option's HP, max HP and gold; card, "
                            "relic and deck effects of the relic itself are not simulated."],
            "options": []}
        if not character or type(ascension) is not int:
            support["reason"] = "character_or_ascension_unknown"
            return support
        try:
            relics = {_id(r["id"]): r for r in self.client.get("/api/relics", {"lang": self.config.lang},
                      deadline=deadline).data.get("items") or [] if isinstance(r, dict) and _id(r.get("id"))}
            cards = self._combat_catalogs(deadline)[0]
        except StatsUnavailable as exc:
            support["reason"] = str(exc)
            return support
        by_name = {}
        for rid, r in relics.items():
            by_name.setdefault(_title(r.get("name")), set()).add(rid)
        try:
            pool = self.client.get("/api/ancient-pools/" + urllib.parse.quote(ancient_id or "", safe=""), {},
                                   deadline=deadline).data if ancient_id else {}
        except StatsUnavailable as exc:
            pool, support["ancient_pool_error"] = {}, str(exc)
        entries = {}
        for group in pool.get("pools") or []:
            for e in (group.get("relics") or []) if isinstance(group, dict) else []:
                if isinstance(e, dict) and _id(e.get("id")):
                    entries[_id(e["id"])] = {"pool": group.get("name"), "condition": e.get("condition")}
        support["ancient_pool"] = {"name": pool.get("name"), "selection": pool.get("selection"),
                                   "description": pool.get("description")}
        deck = view.facts.get("deck")
        facts = deck_facts(deck, cards)
        support["deck_facts"] = facts if facts is not None else {
            "status": "unknown: the permanent deck needs the patched mod (tools/patch_mod_preview.py)"}
        options = []
        for c in view.candidates:
            if c["kind"] != "choose_event_option":
                continue
            d = c["details"]
            matches = by_name.get(_title(d.get("relic_name")), set()) if d.get("relic_name") else set()
            rid = next(iter(matches)) if len(matches) == 1 else None
            options.append({"action_id": c["action_id"], "title": d.get("title"), "relic_id": rid,
                            "match": "exact_name" if rid else ("no_relic" if not d.get("relic_name") else "unmatched")})
        offered = [o["relic_id"] for o in options if o["relic_id"]]
        # Expert marks for HP/gold comparisons: this act's route profile (all variants if unresolved).
        marks, runs_by_act, profiles, map_act = {}, {}, {}, None
        amap = details.get("map")
        if not amap:
            support["limitations"].append("No map on this screen (needs the patched mod's ancient-screen map); "
                                          "routes are not projected and the act variant may be unresolved.")
        cohort, scope = [], self._scope(character, ascension, version)
        if amap:  # the act map is readable at the ancient: its boss names the act variant
            # Resolved before the history sync: on a cold index (a run's first screen) the sync can use up
            # the whole fetch budget, and this act's routes must not be lost with it.
            try:
                boss_rows = [b for b in amap.get("bosses") or [] if isinstance(b, dict)]
                map_act, method, _ = self.resolve_act(run.get("act"), [b.get("name") for b in boss_rows],
                                                      deadline=deadline, boss_ids=[b.get("id") for b in boss_rows])
                support["scope"].update({"act_id": map_act, "act_resolution": method})
                if map_act:
                    self._act_ids[(character, run.get("act"))] = map_act
            except StatsUnavailable as exc:
                support["scope"]["act_resolution"] = "unavailable:" + str(exc)
        try:
            cohort = self._cohort(character, {}, deadline=deadline)
            support["cohort"] = [m["username"] for m in cohort]
            support["history_index"] = self.history.sync(self.client, cohort, scope, deadline=deadline, clock=self.clock)
        except StatsUnavailable as exc:
            support["history_reason"] = str(exc)
        except (OSError, sqlite3.Error) as exc:
            support["history_reason"] = "history_index_" + type(exc).__name__
        try:   # route rows are read from the local index, as far as the sync above got
            act_ids = [self._act_ids.get((character, run.get("act")))]
            if act_ids[0] is None:
                _, _, act_ids = self.resolve_act(run.get("act"), [], deadline=deadline)
            for act_id in act_ids:
                runs = self.history.route_rows(cohort, scope, act_id)
                runs_by_act[act_id] = runs
                if runs:
                    prof = build_route_profile(runs, act_id, min_samples=self.config.min_context_samples)
                    profiles[act_id] = prof
                    group = "wins" if not prof["samples"]["sparse"] else "all"
                    marks.setdefault("hp", {})[act_id] = {"group": group, "boss_arrival_hp_pct":
                                                          prof["hp_pct_checkpoints"][group]["boss_arrival"]}
                    marks.setdefault("gold", {})[act_id] = {"group": group, "shop_arrival_gold":
                                                            prof["shops"][group]["arrival_gold_per_visit"]}
        except StatsUnavailable as exc:
            support.setdefault("history_reason", str(exc))
        except (OSError, sqlite3.Error) as exc:
            support.setdefault("history_reason", "history_index_" + type(exc).__name__)
        for o in options:
            rid = o["relic_id"]
            if rid is None:
                continue
            relic = relics[rid]
            o.update({"name": relic.get("name"), "rarity": relic.get("rarity"), "description": relic.get("description"),
                      "pool_entry": entries.get(rid), "effects": relic_effects(relic)})
            o["state_comparison"] = state_comparison(o["effects"], facts, hp=player.get("hp"), max_hp=player.get("max_hp"),
                                                     gold=player.get("gold"), expert_marks=marks)
        if amap and map_act:
            # The routes keep fetch time of their own when the offers' evidence used the budget up, so the
            # act is planned with the relic whether the statistics were cached (later acts) or not (a run's start).
            self._ancient_map_outlook(support, options, amap, map_act, runs_by_act.get(map_act) or [],
                                      profiles.get(map_act), view, character, version,
                                      deadline=max(deadline, self.clock() + route_reserve_s),
                                      route_state=route_state)
        labels([o for o in options if o["relic_id"]])
        support["options"] = options
        if self.config.elite_readiness_enabled:
            ready = self._readiness_for_view(view, None, deadline=deadline)
            if ready.get("reason"):
                support["elite_gaps_reason"] = ready["reason"]
            support["elite_gaps_by_act"] = {p["act_id"]: sorted({f"{g['need']} ({e['name']})" for e in p["elites"]
                                                                 for g in e.get("gaps") or []})
                                            for p in ready.get("pools") or []}
        matched = sum(o["relic_id"] is not None for o in options)
        support["status"] = "available" if offered and matched == len([o for o in options if o["match"] != "no_relic"]) \
            else "partial" if offered else "unavailable"
        if not offered:
            support["reason"] = "no_matched_relic_options"
        return support

    def _ancient_map_outlook(self, support, options, amap, act_id, runs, profile, view, character, version, *,
                             deadline, route_state=None):
        """Project this act's map from the current state and from each option's resulting HP/max HP/gold.

        The act map is readable at the ancient, so the routes a map screen would list are listed here
        too (``paths``): the relic and the act's route are chosen in the same decision."""
        from .route_paths import plan_paths
        player = view.facts.get("player") or {}
        act = (view.facts.get("run") or {}).get("act")
        outcomes = (route_state or {}).get("outcomes")
        try:
            act_entry, encounters, weak = self._act_context(act_id, deadline)
            risk = self._risk_model(runs, act_id, act_entry, encounters, weak, character, player.get("max_hp"),
                                    version, deadline=deadline)
        except StatsUnavailable as exc:
            support["map_outlook"] = {"status": "unavailable", "reason": str(exc)}
            return
        pool = None
        if self.config.elite_readiness_enabled:
            ready = self._readiness_for_view(view, act_id, deadline=deadline)
            pool = next((p for p in ready.get("pools") or [] if p["relation"] == "current"), None)

        def project(hp, max_hp, gold, candidates=0):
            return plan_paths(amap, hp=hp, max_hp=max_hp, gold=gold, risk=risk, profile=profile, candidates=candidates,
                              max_routes=self.config.route_max_routes, elite_pool=pool, outcomes=outcomes, act=act,
                              character=character, mode=modes.of_run(view.facts.get("run")),
                              **_potion_inputs(view, route_state))
        base = project(player.get("hp"), player.get("max_hp"), player.get("gold"),
                       self.config.route_candidates if self.config.route_planning_enabled else 0)
        if base.get("candidates"):
            support["paths"] = {
                "status": "available",
                "label": "ROUTES FROM THIS ACT'S FIRST ROW TO THE BOSS, as a map screen would list them, projected "
                         "from the CURRENT HP, max HP and gold, before any option here is taken. They are not "
                         "actions: the first node is travelled to on the map screen that follows this choice.",
                "start": base.get("start"), "distinct_routes": base.get("distinct_routes"),
                "non_dominated": base.get("non_dominated"), "truncated": base.get("truncated"),
                "simulation": base.get("simulation"), "candidates": base["candidates"],
                "limitations": [
                    "Projections use pooled fight losses of other players for this character and act "
                    "(map_outlook.hp_risk_classes) and independent fights. The offered relics are NOT modeled: no "
                    "route number includes what a relic does to the deck, the fights, HP or gold.",
                    "death_risk_* is the share of replays in which sampled fight losses used up the HP: a rough "
                    "estimate, not a calibrated probability. p10_* is the 10th percentile across replays; HP below "
                    "0 is kept and means the path fell short by that much.",
                    "selected_for labels say what a path is best at; there is no combined score. Python never chooses."]}
        bosses = [{"id": b.get("id"), "name": b.get("name")} for b in amap.get("bosses") or [] if isinstance(b, dict)]
        support["map_outlook"] = {
            "status": base.get("status"), "reason": base.get("reason"), "act_id": act_id, "bosses": bosses,
            "first_nodes": [{"node": o["node"], "coords": o["coords"], "distinct_routes": o["distinct_routes"],
                             "max_elites": o["max_elites"],
                             "lowest_death_risk_before_boss_pct": o["lowest_death_risk_before_boss_pct"],
                             "fewest_fights_before_next_rest": o["fewest_fights_before_next_rest"]}
                            for o in base.get("by_next_option") or []],
            "distinct_routes": base.get("distinct_routes"), "outlook": base.get("outlook"),
            "route_ranges": base.get("route_ranges"),
            "elite_gaps": base.get("current_act_elite_gaps"), "elite_gap_share": base.get("current_act_elite_gap_share"),
            "hp_risk_classes": {k: {f: c[f] for f in ("mean_pct", "p90_pct", "death_rate_pct", "n", "source")}
                                for k, c in risk["classes"].items()},
            "basis": "current HP/max HP/gold; pooled fight damage for this character and act variant"}
        for o in options:
            if not o.get("relic_id"):
                continue
            sc = o.get("state_comparison") or {}
            hp = (sc.get("hp") or {}).get("hp_after", player.get("hp"))
            max_hp = (sc.get("hp") or {}).get("max_hp_after", player.get("max_hp"))
            gold = (sc.get("gold") or {}).get("gold_after", player.get("gold"))
            if "hp" in sc or "gold" in sc:
                after = project(hp, max_hp, gold)
                o["route_outlook"] = {"start": {"hp": hp, "max_hp": max_hp, "gold": gold}, **(after.get("outlook") or {})}
            else:
                o["route_outlook"] = {"start": {"hp": hp, "max_hp": max_hp, "gold": gold}, **(base.get("outlook") or {}),
                                      "same_as_map_outlook": True,
                                      "note": "no HP/max HP/gold change detected in the relic text"}

    def _encounter_fallback(self, act_entry, encounters, character, max_hp, version, *, deadline):
        """Pooled /api/runs/encounter-stats means and death rates per node class (no percentiles)."""
        from .route_risk import CLASSES
        ids = [_id(e) for e in act_entry.get("encounters") or [] if _id(e)]
        if not ids or not max_hp or type(act_entry.get("index")) is not int:
            return None, {"status": "unavailable", "reason": "act_encounters_or_max_hp_unknown"}
        params = {"act": act_entry["index"] + 1, "room_type": "monster,elite,boss", "encounter": ",".join(ids[:50]),
                  "bracket": self.config.encounter_stats_bracket, "build_id": version, "limit": 200}
        try:
            response = self.client.get("/api/runs/encounter-stats", params, deadline=deadline)
        except StatsUnavailable as exc:
            return None, {"status": "unavailable", "reason": str(exc)}
        rows = response.data.get("encounters")
        if not isinstance(rows, list):
            return None, {"status": "unavailable", "reason": "invalid_encounter_stats"}
        acc = {c: [0, 0.0, 0] for c in CLASSES}
        for row in rows:
            eid = _id(row.get("encounter_id")) if isinstance(row, dict) else None
            room = str(row.get("room_type", "")).lower() if eid else ""
            mine = next((c for c in row.get("characters") or [] if isinstance(c, dict)
                         and _character(c.get("character")) == character), None) if eid else None
            if not mine or _count(mine.get("total")) in (None, 0) or type(mine.get("avg_damage")) not in (int, float):
                continue
            cls = {"elite": "elite", "boss": "boss"}.get(room) or (
                ("early_hallway" if (encounters.get(eid) or {}).get("is_weak") else "later_hallway")
                if room == "monster" else None)
            if cls:
                a = acc[cls]
                a[0] += mine["total"]
                a[1] += mine["avg_damage"] * mine["total"]
                a[2] += _count(mine.get("fatal")) or 0
        result = {c: {"n": n, "mean_pct": round(dmg / n / max_hp * 100, 1), "death_rate_pct": round(f / n * 100, 2)}
                  for c, (n, dmg, f) in acc.items() if n}
        return result, {"status": "available", "bracket": self.config.encounter_stats_bracket, "build_id": version,
                        "percent_basis": f"absolute average damage / current max HP {max_hp} (approximate)",
                        "split": "early = encounters flagged is_weak in the catalog", **response.provenance()}

    def _route_view(self, view, *, deadline, route_state=None):
        from .route_profile import build_route_profile
        run = view.facts.get("run") or {}
        character, ascension, version = self._run_scope(run)
        boss_rows = [b for b in (view.facts.get("screen_details") or {}).get("bosses") or [] if isinstance(b, dict)]
        bosses = [b.get("name") for b in boss_rows]
        support = {
            "tool": "get_expert_route_profile", "schema_version": 3, "source": API_ROOT,
            "label": "OBSERVATIONAL ROUTES OF SELECTED HUMAN PLAYERS; descriptive evidence, not a route "
                     "recommendation, instruction or causal effect",
            "status": "unavailable",
            "scope": {"character": character, "ascension": ascension, "version": version, "players": 1,
                      "game_mode": "standard", "act": run.get("act"), "act_id": None, "act_resolution": None},
            "cohort": {"selection": "character_elo", "min_character_rated_runs": self.config.min_character_runs,
                       "requested_players": self.config.cohort_size, "members": []},
            "definitions": {
                "wins_vs_all": "'all' = every non-abandoned indexed run in scope that entered this act; "
                               "'wins' = the subset that won the whole run.",
                "act_floor": "1-based position in this act's recorded history (may include a non-choice "
                             "opening node such as an ancient).",
                "node_types": "Map icon chosen (map_point_type); 'unknown' is a ? node, see unknown_node_resolved_as.",
                "complete_act_basis": "node_counts_per_act, first_elite and first_shop_act_floor use only runs "
                                      "that reached this act's boss node.",
                "arrival": "HP%/gold on arrival = values recorded after the previous floor.",
                "hallway_fights_before": "Rooms that resolved to a normal monster fight, including ? nodes."},
            "limitations": ["Bounded corpus of the selected players' newest submitted runs; not exhaustive or unbiased.",
                             "Run files do not include the map, so counts mix choice with what the map offered.",
                             "Winners' routes partly reflect stronger decks and HP; they are not causal advice.",
                             "No deck, relic, potion or current-HP conditioning; compare with the current state."],
        }
        if version is None:
            support["limitations"].append("Runs span all game versions; no version filter was applied.")
        if not character or type(ascension) is not int or not 0 <= ascension <= 10:
            support["reason"] = "character_or_ascension_unknown"
            return support
        try:
            act_id, method, candidates = self.resolve_act(run.get("act"), bosses, deadline=deadline,
                                                          boss_ids=[b.get("id") for b in boss_rows])
            support["scope"].update({"act_id": act_id, "act_resolution": method, "act_candidates": candidates})
            if act_id is None:
                support["reason"] = method
                return support
            self._act_ids[(character, run.get("act"))] = act_id
            cohort = self._cohort(character, support["cohort"], deadline=deadline)
        except StatsUnavailable as exc:
            support["reason"] = str(exc)
            return support
        support["cohort"]["members"] = [dict(m) for m in cohort]
        if not cohort:
            support["reason"] = "no_eligible_character_players"
            return support
        scope = self._scope(character, ascension, version)
        try:
            support["history_index"] = self.history.sync(self.client, cohort, scope, deadline=deadline, clock=self.clock)
            runs = self.history.route_rows(cohort, scope, act_id)
        except (OSError, sqlite3.Error) as exc:
            support["reason"] = "history_index_" + type(exc).__name__
            return support
        if runs:
            support["profile"] = build_route_profile(runs, act_id, min_samples=self.config.min_context_samples)
            support["status"] = "partial" if support["profile"]["samples"]["sparse"] else "available"
        else:
            support["reason"] = "no_indexed_runs_for_act"
        if self.config.route_planning_enabled:
            self._route_planning(view, support, runs, act_id, character, version,
                                 route_state=route_state, deadline=deadline)
        return support

    def _risk_model(self, runs, act_id, act_entry, encounters, weak, character, max_hp, version, *, deadline):
        from .route_risk import build_risk_model
        min_n = self.config.min_context_samples
        risk = build_risk_model(runs, act_id, weak_ids=weak, min_samples=min_n)
        if any(c["n"] < min_n for c in risk["classes"].values()):
            fallback, record = self._encounter_fallback(act_entry, encounters, character, max_hp,
                                                        version, deadline=deadline)
            risk = build_risk_model(runs, act_id, weak_ids=weak, min_samples=min_n, fallback=fallback)
            risk["encounter_stats_fallback"] = record
        risk["basis"] = ("% of max HP per node, from indexed runs of the cohort (n >= "
                         f"{min_n} for p90); encounter_stats fallback has means and death rates only")
        return risk

    def _act_context(self, act_id, deadline):
        acts, encounters = self._catalogs(deadline)
        act_entry = next((a for a in acts if _id(a["id"]) == act_id), {})
        weak = {_id(e) for e in act_entry.get("encounters") or []
                if _id(e) and (encounters.get(_id(e)) or {}).get("is_weak") is True}
        return act_entry, encounters, weak

    def _route_planning(self, view, support, runs, act_id, character, version, *, route_state, deadline):
        from .route_paths import plan_paths, plan_status
        player = view.facts.get("player") or {}
        details = view.facts.get("screen_details") or {}
        try:
            act_entry, encounters, weak = self._act_context(act_id, deadline)
        except StatsUnavailable as exc:
            support["paths"] = {"status": "unavailable", "reason": str(exc)}
            return
        risk = self._risk_model(runs, act_id, act_entry, encounters, weak, character, player.get("max_hp"),
                                version, deadline=deadline)
        from .route_risk import public_risk
        support["hp_risk"] = public_risk(risk)
        # Kept for the route_projection what-if tool on later non-map screens of this act.
        self.last_route_model = {"act": view.facts["run"].get("act"), "risk": risk, "profile": support.get("profile")}
        plan = (route_state or {}).get("plan")
        here = tuple(c for c in [(details.get("current_position") or {}).get("col"),
                                 (details.get("current_position") or {}).get("row")])
        coords = [tuple(c) for c in (plan or {}).get("coords") or []]
        previous = None
        if plan and plan["act"] == view.facts["run"].get("act") and coords:
            if here in coords:
                previous = [list(c) for c in coords[coords.index(here) + 1:]]
            elif here == tuple(plan.get("start") or ()):
                # Still where the plan was made (a plan chosen with the ancient's relic starts here):
                # the whole planned route lies ahead and is listed as the previous plan.
                previous = [list(c) for c in coords]
        pool = None
        if self.config.elite_readiness_enabled:
            support["elite_readiness"] = self._readiness_for_view(view, act_id, deadline=deadline)
            pool = next((p for p in support["elite_readiness"].get("pools") or [] if p["relation"] == "current"), None)
        support["paths"] = plan_paths(details, hp=player.get("hp"), max_hp=player.get("max_hp"), gold=player.get("gold"),
                                      risk=risk, profile=support.get("profile"),
                                      candidates=self.config.route_candidates, max_routes=self.config.route_max_routes,
                                      previous_nodes=previous, elite_pool=pool,
                                      outcomes=(route_state or {}).get("outcomes"),
                                      act=view.facts["run"].get("act"), character=character,
                                      mode=modes.of_run(view.facts.get("run")),
                                      **_potion_inputs(view, route_state))
        support["paths"]["limitations"] = [
            "Projections assume current max HP, pooled class damage and independent fights; deck, relics "
            "and event effects beyond recorded HP loss are not modeled.",
            "Potions (start.potions) enter the replays only: each held potion saves its average HP when drunk and "
            "each survived fight rolls the drop chance. The pooled losses already include the potions those "
            "players drank, so potion figures lean optimistic; a potion bought at a shop is not projected.",
            "Fight losses are HP removed on the floor (the run files' damage_taken, before healing). After a "
            "survived fight the projection adds that class's recovery_pct, the HP the pooled players regained on "
            "the same floor; your own healing relics and potions are not read.",
            "death_risk_* is the share of replays in which sampled fight losses (times agent_loss_scale) used up "
            "the HP: a rough estimate from other players' fights, not a calibrated probability. p10_* is the 10th "
            "percentile across replays; HP below 0 is kept and means the path fell short by that much.",
            "The loss samples come from strong players whose fights usually cost little; agent_loss_scale corrects "
            "only for this run's own finished fights, separately for hallway fights and for elites/bosses, and "
            "each group starts at 1.",
            "Simulated rest choices follow the experts' HEAL share in that HP band; heal size is measured, not assumed.",
            "selected_for labels say what a path is best at; there is no combined score. Python never chooses."]
        if route_state is not None:
            support["route_plan_status"] = plan_status(
                plan, act=view.facts["run"].get("act"), details=details, hp=player.get("hp"),
                max_hp=player.get("max_hp"), gold=player.get("gold"),
                relics=[str(r.get("id") or r.get("name")) for r in view.facts.get("relics") or []],
                potions=[str(p.get("id") or p.get("name")) for p in view.facts.get("potions") or []],
                outcomes=route_state.get("outcomes") or [], risk=risk,
                hp_tolerance=self.config.replan_hp_tolerance_pct, gold_tolerance=self.config.replan_gold_tolerance,
                elite_pool=pool, elite_steps=self.config.elite_trigger_steps, character=character)
        if support["status"] == "unavailable" and support["paths"].get("status") == "available":
            support["status"] = "partial"

    def bulk_sync(self, character, ascension, *, max_new_runs, max_seconds, progress=None):
        """Fill the local run corpus before play (the per-decision sync is deliberately small)."""
        character = _character(character)
        version = self.game_build if self.config.match_version else None
        stop = self.clock() + max_seconds
        cohort = self._cohort(character, {}, deadline=stop)
        if not cohort:
            raise StatsUnavailable("no_eligible_character_players")
        scope, total, idle = self._scope(character, ascension, version), 0, 0
        while total < max_new_runs and self.clock() < stop and idle < 2:
            result = self.history.sync(self.client, cohort, scope, deadline=stop, clock=self.clock)
            total += result["new_runs"]
            paging = any(p["status"] == "next_page_pending" for p in result["players"])
            idle = 0 if result["new_runs"] or paging else idle + 1
            if progress:
                progress(total, result)
        return {"cohort": [m["username"] for m in cohort], "new_runs": total, "scope": scope}


def _potion_inputs(view, route_state) -> dict:
    """plan_paths' potion arguments: names held (None when not observed), slots, who drinks them."""
    held = view.facts.get("potions")
    return {"potions": None if not isinstance(held, list) else [str(p.get("id") or p.get("name")) for p in held],
            "potion_slots": view.facts.get("max_potion_slots"),
            "combat_delegated": bool((route_state or {}).get("combat_delegated"))}
