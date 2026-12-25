"""Joining source entities into catalog entities under constraints. Pure.

Edges arrive in batches, one batch per rule, strongest rule first. Within a batch the order of
edges does not matter: they form components over the current clusters, and **a component is
accepted or refused as a whole**. It is refused when it would put two clusters of one
*exclusive* source together (two Discogs artists), two clusters with different *tags* (two
ISRCs) or a pair the user rejected. So an ambiguous match joins nothing instead of whichever
candidate happened to come first.

An edge that could not be accepted even alone is skipped before components are formed: the
question is already settled by a stronger rule and must not spoil its neighbours.
"""

from collections import defaultdict
from collections.abc import Iterable, Mapping, Sequence
from typing import NamedTuple

from uyemanager.domain.catalog import (
    CONFIDENCE,
    CatalogSource,
    MatchMethod,
    SourceKey,
)


class Edge(NamedTuple):
    a: SourceKey
    b: SourceKey
    method: MatchMethod


class Clusters:
    """Union-find over source keys. Only joined keys take memory; any other key is alone.

    ``tags`` gives some keys a code of their own; keys with different codes are never merged.
    """

    def __init__(
        self,
        exclusive: Iterable[CatalogSource] = (),
        tags: Mapping[SourceKey, str] | None = None,
    ) -> None:
        self._exclusive = frozenset(exclusive)
        self._tags = tags or {}
        self._root: dict[SourceKey, SourceKey] = {}
        self._members: dict[SourceKey, list[SourceKey]] = {}
        self._rejected: defaultdict[SourceKey, set[SourceKey]] = defaultdict(set)
        self._reasons: dict[SourceKey, Edge] = {}

    def find(self, key: SourceKey) -> SourceKey:
        return self._root.get(key, key)

    def members(self, key: SourceKey) -> Sequence[SourceKey]:
        root = self.find(key)
        return self._members.get(root) or (root,)

    def same(self, a: SourceKey, b: SourceKey) -> bool:
        return self.find(a) == self.find(b)

    def joined(self) -> list[Sequence[SourceKey]]:
        """Every cluster of two or more, in a stable order."""
        return [sorted(members) for _, members in sorted(self._members.items())]

    def reason(self, key: SourceKey) -> Edge | None:
        """Return the strongest accepted edge at *key*, or ``None`` if it was never joined."""
        return self._reasons.get(key)

    def has(self, key: SourceKey, source: CatalogSource) -> bool:
        return any(member.source is source for member in self.members(key))

    def reject(self, a: SourceKey, b: SourceKey) -> None:
        """Forbid *a* and *b* from ever sharing a cluster. Call before any joining."""
        self._rejected[a].add(b)
        self._rejected[b].add(a)

    def confirm(self, a: SourceKey, b: SourceKey) -> bool:
        """Join on the user's word, which overrides exclusivity and tags but not a rejection."""
        roots = sorted({self.find(a), self.find(b)})
        if self._separates_rejected(roots):
            return False
        self._join(roots)
        self._note(Edge(a, b, MatchMethod.decision))
        return True

    def can_join(self, a: SourceKey, b: SourceKey) -> bool:
        """Whether *a* and *b* are apart and nothing forbids joining just the two."""
        ra, rb = self.find(a), self.find(b)
        return ra != rb and self._allowed([ra, rb])

    def merge(self, edges: Iterable[Edge]) -> int:
        """Apply one batch; return how many clusters disappeared into others."""
        usable = [edge for edge in sorted(set(edges)) if self.can_join(edge.a, edge.b)]
        components = _components([(self.find(e.a), self.find(e.b)) for e in usable])
        accepted: set[SourceKey] = set()
        joined = 0
        for roots in components:
            if self._allowed(roots):
                joined += len(roots) - 1
                accepted.add(self._join(roots))
        for edge in usable:
            if self.find(edge.a) in accepted:
                self._note(edge)
        return joined

    def _allowed(self, roots: Sequence[SourceKey]) -> bool:
        for source in self._exclusive:
            if sum(self.has(root, source) for root in roots) > 1:
                return False
        return not self._mixes_tags(roots) and not self._separates_rejected(roots)

    def _mixes_tags(self, roots: Sequence[SourceKey]) -> bool:
        if not self._tags:
            return False
        # Whole sets are compared, so a cluster the user confirmed across tags can still grow.
        held = {
            frozenset(self._tags[member] for member in self.members(root) if member in self._tags)
            for root in roots
        }
        return len(held - {frozenset()}) > 1

    def _separates_rejected(self, roots: Sequence[SourceKey]) -> bool:
        if not self._rejected:
            return False
        together = {member for root in roots for member in self.members(root)}
        return any(
            not self._rejected[member].isdisjoint(together)
            for member in together
            if member in self._rejected
        )

    def _join(self, roots: Sequence[SourceKey]) -> SourceKey:
        root = min(roots)
        merged = [member for old in roots for member in self.members(old)]
        for old in roots:
            self._members.pop(old, None)
        for member in merged:
            self._root[member] = root
        if len(merged) > 1:
            self._members[root] = merged
        return root

    def _note(self, edge: Edge) -> None:
        for key in (edge.a, edge.b):
            held = self._reasons.get(key)
            if held is None or CONFIDENCE[edge.method] > CONFIDENCE[held.method]:
                self._reasons[key] = edge


def _components(pairs: Sequence[tuple[SourceKey, SourceKey]]) -> list[list[SourceKey]]:
    neighbours: defaultdict[SourceKey, list[SourceKey]] = defaultdict(list)
    for a, b in pairs:
        neighbours[a].append(b)
        neighbours[b].append(a)
    components: list[list[SourceKey]] = []
    seen: set[SourceKey] = set()
    for start in neighbours:
        if start in seen:
            continue
        seen.add(start)
        component, stack = [], [start]
        while stack:
            node = stack.pop()
            component.append(node)
            for other in neighbours[node]:
                if other not in seen:
                    seen.add(other)
                    stack.append(other)
        components.append(sorted(component))
    return components
