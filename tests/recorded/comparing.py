"""Says in words what differs between two recordings (`recorded.sh compare`), scene by scene: where, and the old and the new
piece with a few words round it. Nothing that is in one and not in the other is passed over.

**Ids** are labels numbered as they were met, so one more id made early moves every later number. They are therefore paired as
the two recordings are read side by side: the first time an old one stands where a new one does, they are the same; where
either is met with another later, a link between two places has changed, and that is told."""
import json
import re
from difflib import SequenceMatcher

LABEL = re.compile(r'<id (\d+)((?:, [^<>]*)?)>')
MOST_LINES = 20  # of one scene
AROUND = 40      # characters shown on either side of what differs
PIECE = 160      # the most shown of a piece


class Comparison:
    """Two recordings of one scene."""

    def __init__(self, old, new):
        self.to_new, self.to_old = {}, {}  # a label's number -> (the other's, where they were first paired)
        self.found = []  # (where, a text that the places alike share, what was, what is)
        # What the tools did and what the log warns of come first: a scene says no more than `MOST_LINES`.
        for name in sorted([*old, *(name for name in new if name not in old)], key=lambda name: name not in ('ran', 'log')):
            if name not in old or name not in new:
                self.tell(name, 'is only in the ' + ('new' if name in new else 'old') + ' recording', None, None)
            elif name == 'calls':
                self.clients(old[name], new[name])
            elif name == 'events' and all(isinstance(run, list) for run in [*old[name], *new[name]]):
                self.listed(old[name], new[name], lambda place, run: f'run {place + 1}', 'events', self.run)
            elif name == 'requests' and isinstance(old[name], list) and isinstance(new[name], list):
                self.listed(old[name], new[name], self.request_name, 'requests')
            else:
                self.walk(old[name], new[name], name)

    def clients(self, old, new):
        def calls(one, other, where):
            self.listed(one['calls'], other['calls'], lambda place, made: f'{where}, call {place + 1} ({made["method"]})', where)
        self.listed(old, new, lambda place, client: f'client {place + 1} ({client["client"]})', 'clients', calls)

    def run(self, old, new, where):
        def name(place, item):
            event = item.get('event') or {}
            return f'{where}, event {place + 1} ({event.get("type") or item.get("notice") or "the stream is ended"})'
        self.listed(old, new, name, where)

    @staticmethod
    def request_name(place, made):
        return f'request {place + 1} ({made["method"]} {made["path"]})'

    def tell(self, where, what, old, new):
        self.found.append((where, what, old, new))

    # Walking.

    def walk(self, old, new, where):
        if type(old) is not type(new) and not (isinstance(old, (int, float)) and isinstance(new, (int, float))):
            return self.tell(where, 'is another', text_of(old), text_of(new))
        if isinstance(old, (dict, list)):
            one, other = text_of(old), text_of(new)
            if one == other:
                return self.paired(one, other, where)
            return (self.members if isinstance(old, dict) else self.items)(old, new, where)
        if isinstance(old, str):
            return self.text(old, new, where)
        if old != new or type(old) is not type(new):
            self.tell(where, 'is another', text_of(old), text_of(new))

    def members(self, old, new, where):
        """Two objects: the members of each, and the order they stand in."""
        pairs, left = [], list(new)
        for name in old:
            other = self.same_name(name, left)
            if other is None:
                self.tell(f'{where}.{name}', 'is gone', text_of(old[name]), None)
            else:
                left.remove(other)
                pairs.append((name, other))
        for name in left:
            self.tell(f'{where}.{name}', 'is new', None, text_of(new[name]))
        ordered = [name for name in new if name not in left]
        if [other for _name, other in pairs] != ordered:
            self.order([name for name, _other in pairs], ordered, f'{where}: the members stand in another order')
        for name, other in pairs:
            self.paired(name, other, f'{where}, the name {name}')
            self.walk(old[name], new[other], f'{where}.{name}')

    def same_name(self, name, among):
        """The name in the new object that stands for `name`, whose ids may have other numbers."""
        if not LABEL.search(name):
            return name if name in among else None
        wanted = LABEL.sub(lambda found: f'<id {self.to_new[found[1]][0]}{found[2]}>' if found[1] in self.to_new else found[0], name)
        if wanted in among:
            return wanted
        return next((each for each in among if LABEL.sub('<id>', each) == LABEL.sub('<id>', name)
                     and not any(found[1] in self.to_old for found in LABEL.finditer(each))), None)

    def order(self, old, new, where):
        moved = [name for place, name in enumerate(new) if place >= len(old) or old[place] != name]
        self.tell(where, '', ', '.join(old[:12]), ', '.join(new[:12]) + f' (moved: {", ".join(moved[:6])})')

    def items(self, old, new, where):
        """Two lists: of things with names, by their names, and their order; of others, in their order."""
        names, others = [name_of(item) for item in old], [name_of(item) for item in new]
        if old and new and None not in names and None not in others and len(set(names)) == len(names) and len(set(others)) == len(others):
            there = dict(zip(others, new))
            for place, (name, item) in enumerate(zip(names, old)):
                if name in there:
                    self.walk(item, there[name], f'{where}[{place}] ({name})')
                else:
                    self.tell(f'{where}[{place}] ({name})', 'is gone', text_of(item), None)
            for place, (name, item) in enumerate(zip(others, new)):
                if name not in names:
                    self.tell(f'{where}[{place}] ({name})', 'is new', None, text_of(item))
            one, other = [name for name in names if name in there], [name for name in others if name in names]
            if one != other:
                place = next(place for place, pair in enumerate(zip(one, other)) if pair[0] != pair[1])
                self.tell(f'{where}: another order from [{place}] on', '', ', '.join(one[place:place + 8]),
                          ', '.join(other[place:place + 8]))
            return
        self.listed(old, new, lambda place, _item: f'{where}[{place}]', where)

    def listed(self, old, new, name, what, walk=None):
        """Two lists of anything, those alike put side by side; `name(place, item)` says where one is, by its old place."""
        walk = walk or self.walk
        for start, end, begin, until in beside(old, new, shape):
            # Where a stretch of them differs, each is put beside one of its kind.
            stretch = beside(old[start:end], new[begin:until], kind) if end - start != until - begin or end - start > 1 else [(0, 1, 0, 1)]
            for first, last, other, final in stretch:
                both = last - first if last - first == final - other else 0
                for place in range(both):
                    walk(old[start + first + place], new[begin + other + place], name(start + first + place, old[start + first + place]))
                for place in range(start + first + both, start + last):
                    self.tell(name(place, old[place]), 'is gone', text_of(old[place]), None)
                for place in range(begin + other + both, begin + final):
                    self.tell(f'{name(place, new[place])} of the new ones', 'is new', None, text_of(new[place]))

    def text(self, old, new, where):
        if LABEL.sub('<id>', old) != LABEL.sub('<id>', new):
            return self.tell(where, 'is another', *pieces(old, new))
        self.paired(old, new, where)

    def paired(self, old, new, where):
        """Pair the ids of two texts that are alike but for their numbers."""
        if '<id ' not in old:
            return
        for one, other in zip(LABEL.finditer(old), LABEL.finditer(new)):
            if one[2] != other[2]:
                self.tell(where, 'is another', one[0], other[0])
                continue
            known, back = self.to_new.get(one[1]), self.to_old.get(other[1])
            if known is None and back is None:
                self.to_new[one[1]], self.to_old[other[1]] = (other[1], where), (one[1], where)
            elif known is None or known[0] != other[1]:
                self.tell(where, 'names another thing', f'the one of {known[1]}' if known else 'an id met here first',
                          f'the one of {back[1]}' if back else 'an id met here first')

    # Saying it.

    def lines(self):
        """What differs, the same difference at several places said once."""
        groups = {}
        for where, what, old, new in self.found:
            groups.setdefault((what, old, new) if what != 'names another thing' else (what, where), []).append((where, what, old, new))
        # What is alike but for a number that went up with the one before it is one thing, too.
        merged = {}
        for alike in groups.values():
            where, what, old, new = alike[0]
            key = (re.sub(r'\d+', '#', re.sub(r'\([^()]*\)', '', where)), what) if is_number(old) and is_number(new) else id(alike)
            merged.setdefault(key, []).extend(alike)
        made = []
        for alike in merged.values():
            where, what, old, new = alike[0]
            made.append([f'  {where} {what}'.rstrip(), *([f'      was: {old}'] if old is not None else []),
                         *([f'      is:  {new}'] if new is not None else []),
                         *([f'      and so at {len(alike) - 1} more places, as {alike[1][0]}'] if len(alike) > 1 else [])])
        return made


def is_number(text):
    return text is not None and re.fullmatch(r'-?\d+(\.\d+)?|"\d+"|\d+', text) is not None


def name_of(item):
    """The name by which a tool of a request, or another thing that has one, is told from those beside it."""
    if isinstance(item, dict):
        for holder in (item, item.get('function')):
            if isinstance(holder, dict) and isinstance(holder.get('name'), str) and ('description' in holder or 'parameters' in holder):
                return holder['name']
    return None


def shape(item):
    """What an item is compared by as two lists are put side by side: all of it but its ids and its own number."""
    if isinstance(item, dict) and 'sequence' in item:
        item = {name: value for name, value in item.items() if name != 'sequence'}
    return LABEL.sub('<id>', text_of(item))


def kind(item):
    """What sort of thing an item is: an event by its type and what it is of, a request by where it goes, another by its members."""
    if isinstance(item, dict) and isinstance(item.get('event'), dict):
        made = item['event'].get('json', item['event'])
        return 'event', made.get('type'), made.get('stepName'), made.get('toolCallName'), made.get('activityType'), made.get('name')
    if isinstance(item, dict):
        return item.get('method'), item.get('path'), item.get('role'), *item
    return type(item).__name__


def beside(old, new, alike):
    """The stretches of two lists, those side by side that `alike` gives the same for: (start, end) in each."""
    found = SequenceMatcher(None, [alike(item) for item in old], [alike(item) for item in new], False)
    return [places for _tag, *places in found.get_opcodes()]


def text_of(value):
    return json.dumps(value, ensure_ascii=False)


def pieces(old, new):
    """What differs between two texts, each with a few words round it."""
    start = 0
    most = min(len(old), len(new))
    while start < most and old[start] == new[start]:
        start += 1
    end = 0
    while end < most - start and old[-1 - end] == new[-1 - end]:
        end += 1
    while start and not old[start - 1].isspace():  # from the beginning of the word
        start -= 1
    while end and not old[len(old) - end].isspace():
        end -= 1

    def piece(text):
        stop = len(text) - end
        middle = text[start:stop]
        if len(middle) > PIECE:
            middle = f'{middle[:PIECE]}… ({len(middle)} characters)'
        left, right = text[max(0, start - AROUND):start], text[stop:stop + AROUND]
        return ('…' if start > AROUND else '') + f'{left}[{middle}]{right}'.replace('\n', '⏎') + ('…' if stop + AROUND < len(text) else '')
    return piece(old), piece(new)


def shortened(line):
    return line if len(line) <= 400 else f'{line[:400]}… ({len(line)} characters)'


def differing(old, new):
    """Each scene that differs, with the lines that say how."""
    found = {}
    for name in [*old, *(name for name in new if name not in old)]:
        if name not in new or name not in old:
            found[name] = [f'  the scene is only in the {"old" if name in old else "new"} recording']
            continue
        if text_of(old[name]) == text_of(new[name]):
            continue
        groups = Comparison(old[name], new[name]).lines()
        if not groups:
            if LABEL.sub('<id>', text_of(old[name])) != LABEL.sub('<id>', text_of(new[name])):
                found[name] = ['  something differs that the comparison has no words for: see `git diff --no-index` of the two files']
            continue  # else the ids have other numbers, and every link is as it was
        lines, shown = [], 0
        for group in groups:
            if lines and len(lines) + len(group) > MOST_LINES:
                break
            lines += map(shortened, group)
            shown += 1
        if shown < len(groups):
            lines.append(f'  and {len(groups) - shown} more differences')
        found[name] = lines
    return found


def main(old, new):
    import keeping
    found = differing(keeping.read(old), keeping.read(new))
    for name, lines in found.items():
        print('\n'.join([f'{name}:', *lines, '']))
    print('RECORDINGS DIFFER' if found else 'RECORDINGS AGREE')
    return 1 if found else 0
