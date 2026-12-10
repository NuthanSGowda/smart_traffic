"""Road graph built from map.json (two-way roads -> two directed edges) + dynamic-cost Dijkstra + alternate routes."""
from __future__ import annotations
import heapq
from math import inf

FACTOR = {"FREE_FLOW": 1.0, "MODERATE": 1.2, "RUSH_HOUR": 1.5, "HEAVY": 2.5, "INCIDENT": 3.5,
          "EMERGENCY": 1.2, "CAMERA_FAILURE": 1.0, "ROAD_BLOCK": inf}
INTERSECTION_DELAY_S = 8.0


class Network:
    def __init__(self, cfg):
        self.roads = {r.id: r for r in cfg.roads}
        self.edges = {}          # edge id -> (road_id, from, to)
        self.out: dict[str, list[str]] = {j.id: [] for j in cfg.junctions}
        self.blocked: set[str] = set()   # road ids closed by the operator
        for r in cfg.roads:
            self.edges[r.id] = (r.id, r.from_, r.to)
            self.out[r.from_].append(r.id)
            if r.two_way:
                self.edges[r.id + "~r"] = (r.id, r.to, r.from_)
                self.out[r.to].append(r.id + "~r")

    def name(self, edge_id: str) -> str:
        return self.roads[self.edges[edge_id][0]].name or edge_id

    def cost(self, edge_id: str, states: dict) -> float:
        road_id, _, to = self.edges[edge_id]
        if road_id in self.blocked:
            return inf
        r = self.roads[road_id]
        f = FACTOR.get(states.get(to, {}).get("scenario", "FREE_FLOW"), 1.0)
        return r.distance_m / (r.speed_limit_kmh / 3.6) * f + INTERSECTION_DELAY_S

    def shortest(self, src: str, dst: str, states: dict, banned=frozenset()):
        """Dijkstra. Returns (cost_s, [edge ids]) or (inf, [])."""
        if src == dst:
            return 0.0, []
        best, heap = {src: 0.0}, [(0.0, src, [])]
        while heap:
            c, n, path = heapq.heappop(heap)
            if n == dst:
                return c, path
            if c > best.get(n, inf):
                continue
            for e in self.out.get(n, []):
                nxt = self.edges[e][2]
                w = self.cost(e, states)
                if nxt in banned or w == inf:
                    continue
                if c + w < best.get(nxt, inf):
                    best[nxt] = c + w
                    heapq.heappush(heap, (c + w, nxt, path + [e]))
        return inf, []

    def _via(self, src, edge_id, dst, states):
        c = self.cost(edge_id, states)
        nxt = self.edges[edge_id][2]
        if c == inf:
            return inf
        if nxt == dst:
            return c
        return c + self.shortest(nxt, dst, states, banned={src})[0]

    def alternate(self, src, edge_id, dst, states, threshold_s):
        """Best route to dst that does NOT start with edge_id, if it beats the direct route by > threshold."""
        direct = self._via(src, edge_id, dst, states)
        best_e, best_c = None, inf
        for e in self.out[src]:
            if e == edge_id:
                continue
            c = self._via(src, e, dst, states)
            if c < best_c:
                best_e, best_c = e, c
        if best_e is None or best_c == inf:
            return None
        if best_c + threshold_s < direct:
            return {"edge": best_e, "time_s": round(best_c), "saves_s": None if direct == inf else round(direct - best_c)}
        return None
