"""What an agent has seen of a plan as it stands (step 25, WP-466): its looks (`tools.plan_looks`), which speak of versions and places, held against the plan as `project_plans`
reads it now. By it the tools that change a plan refuse what was made from something older (`tools.project_plan_changes`), and the list of a plan's sections says what changed since the agent was given it.
Reads the older versions a look is of, through the stores the answer has; writes nothing."""
from typing import Any, Dict, List, Optional, Tuple

from ..plan_sections import Sections
from .plan_looks import ALL, PART, PlanLooks
from .plan_looks import NONE as UNSEEN

# How many versions older than the newest are read for the one that changed a section: a refusal looks inside the tasks' transaction, and the agent needs the text more than the number.
VERSIONS_LOOKED = 5


def opening_of(sections: Sections) -> Tuple[int, int]:
    """Where the opening of a document begins and ends (`Answer.opening`)."""
    found = sections.all
    if not found:
        return 0, 0
    title = 0 if found[0].level else 1
    if title < len(found) and found[title].end == found[-1].end:
        return found[0].start, found[title].own_end
    return found[0].start, found[0].own_end if title else found[0].start


class Sight:
    """What the agent whose call it is has seen of the plan that `answer` reads: by the request its reply answered, held against the plan as it is now."""

    def __init__(self, answer: Any, looks: Optional[PlanLooks], texts: Optional[Dict[int, Optional[str]]] = None):
        self.answer, self.plan = answer, answer.plan['id']  # a `project_plans.Answer`
        self.looks: PlanLooks = looks if looks is not None else PlanLooks()
        self._texts: Dict[int, Optional[str]] = dict(texts or {})  # of the versions looked at, where the answer has no stores to read them from
        self._taken: Dict[int, Sections] = {}
        self._owns: Dict[int, Dict[str, List[Tuple[int, int]]]] = {}
        self._seen: Dict[Tuple[str, Optional[int], int], Optional[Tuple[int, int, int]]] = {}  # what `own` found, which goes by nothing else

    def _text(self, version: int) -> Optional[str]:
        """The document's text in a version; None for one that is no longer kept, of which nothing can be said."""
        if version == self.answer.reading.version:
            return self.answer.reading.sections.text
        if version not in self._texts:
            self._texts[version] = (self.answer.stores.project_plans.version(self.plan, version) or {}).get('text')
        return self._texts[version]

    def _sections(self, version: int) -> Sections:
        if version == self.answer.reading.version:
            return self.answer.reading.sections
        if version not in self._taken:
            self._taken[version] = Sections(self._text(version) or '')
        return self._taken[version]

    def _part(self, version: int, start: int, end: int) -> str:
        return self.looks.part(self.plan, version, self._text(version) or '', start, end)

    def document(self) -> bool:
        """Whether all of the document was seen as it is now; so too where it has no text."""
        text = self.answer.reading.sections.text
        return not text.strip() or any(self._text(version) == text and self._part(version, 0, len(text)) == ALL for version in self.looks.versions(self.plan))

    def _places(self, version: int, index: Optional[int], seen: Tuple[str, ...] = ()) -> List[Tuple[int, int]]:
        """Where a section, None for the opening, stands in a version with the very text it has now. With `seen`, a version is taken apart only where that text was seen in it to
        one of these extents."""
        answer = self.answer
        start, end = answer.opening if index is None else (answer.all[index].start, answer.all[index].end)
        if version == answer.reading.version:
            return [(start, end)]
        said, text = answer.reading.sections.text[start:end], self._text(version) or ''
        at = text.find(said)
        while seen and at >= 0 and self._part(version, at, at + len(said)) not in seen:
            at = text.find(said, at + 1)
        if at < 0:
            return []
        sections = self._sections(version)
        stands = [opening_of(sections)] if index is None else [(section.start, section.end) for section in sections.all if section.level]
        return [(start, end) for start, end in stands if text[start:end] == said]

    def had(self, index: Optional[int]) -> str:
        """How much was seen of a section, None for the opening, as it is now."""
        return self.given(index)[0]

    def given(self, index: Optional[int]) -> Tuple[str, Optional[int]]:
        """The same, and the version in which all of it was, the newest of them; None for not all."""
        found = UNSEEN
        for version in self.looks.versions(self.plan):
            for start, end in self._places(version, index, (ALL, PART) if found == UNSEEN else (ALL,)):
                part = self._part(version, start, end)
                if part == ALL:
                    return ALL, version
                found = part if part == PART else found
        return found, None

    def own(self, index: int, most: Optional[int] = None, since: int = 0) -> Optional[Tuple[int, int, int]]:
        """Where a section's own text, up to the next heading of any size, or the first `most` characters of it, was seen as it is now: (the newest version after `since` in which it was, from
        where to where in that); None for nowhere. By that text alone, whatever became of the smaller sections in it and of what stands round it."""
        sections = self.answer.reading.sections
        said = sections.own(sections.all[index]).rstrip()
        most = None if most is None or most >= len(said) else most
        if (said, most, since) not in self._seen:  # a document may have thousands of sections with the same text
            self._seen[said, most, since] = self._own(said, most, since)
        return self._seen[said, most, since]

    def _own(self, said: str, most: Optional[int], since: int) -> Optional[Tuple[int, int, int]]:
        for version in self.looks.versions(self.plan):
            if version <= since:
                break  # the newest come first
            if version not in self._owns:
                found: Dict[str, List[Tuple[int, int]]] = {}
                then = self._sections(version)
                for section in then.all:
                    found.setdefault(then.own(section).rstrip(), []).append((section.start, section.own_end))
                self._owns[version] = found
            for start, end in self._owns[version].get(said, ()):
                end = min(end, start + len(said) if most is None else start + most)
                if self._part(version, start, end) == ALL:
                    return version, start, end
        return None

    def given_before(self, index: int) -> Optional[int]:
        """The newest version of which the agent was given some of a section that has another text now; None for none."""
        kept = self.answer.reading.sections.keep(self.answer.all[index])
        for version in self.looks.versions(self.plan):
            if self._text(version) is not None:
                section = self._sections(version).find(kept)[1]
                if section is not None and self._part(version, section.start, section.end) != UNSEEN:
                    return version
        return None

    def changed_in(self, index: int, since: int) -> Tuple[int, bool]:
        """The version, after `since`, in which a section got the text it has now, and True; False with the oldest of `VERSIONS_LOOKED` where it had that text already."""
        kept = [each['version'] for each in self.answer.plan['versions'] if each['version'] > since]
        found = kept[0]
        for version in kept[1:VERSIONS_LOOKED + 1]:
            if not self._places(version, index):
                return found, True
            found = version
        return found, len(kept) <= VERSIONS_LOOKED + 1

    def _changed_since(self, index: int) -> Optional[int]:
        """The version since which something the agent was given of a section, none of which it was given as it is now, has changed; None where nothing has: a section of which it was
        given one of the smaller ones, that stands, has not changed for it, whatever became of the others."""
        answer = self.answer
        section = answer.all[index]
        if not section.level or answer.alike[section.words, section.above] > 1:
            return None  # one of several alike is found again by its text alone (`Sections.find`), so none of them is known to have changed
        kept, now = answer.reading.sections.keep(section), answer.reading.sections.whole(section)
        for version in self.looks.versions(self.plan):
            text = self._text(version)
            was = self._sections(version).find(kept)[1] if text is not None else None
            part = self._part(version, was.start, was.end) if was is not None else UNSEEN
            if text is None or was is None or part == UNSEEN:
                continue
            stands = part != ALL and all(text[start:end].strip() in now for start, end in self.looks.pieces(self.plan, version, was.start, was.end))
            return None if stands else version
        return None

    def news(self, index: int) -> str:
        """What the list of sections says of one, for an agent that was given it: that it has it, or in which version it changed since; '' for nothing to say, as of one it was never
        given, or given a part of as it is."""
        part = self.had(index)
        since = self._changed_since(index) if part == UNSEEN else None
        if since is not None and since < self.answer.reading.version:
            version, exact = self.changed_in(index, since)
            return f'changed in version {version}{"" if exact else " or one before it"}, after you were given it'
        return 'you have it, unchanged' if part == ALL else ''


__all__ = ['Sight', 'VERSIONS_LOOKED', 'opening_of']
