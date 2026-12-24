from contextlib import contextmanager


class Board:
    LIMIT = 100

    def __init__(self):
        self._cards = []
        self.listeners = []
        self._undo = []
        self._redo = []
        self._depth = 0
        self._start = None

    def _find(self, name):
        for card in self._cards:
            if card["name"] == name:
                return card
        raise ValueError(f"No card named {name}")

    def _copy(self):
        return [{"name": card["name"], "tags": list(card["tags"])} for card in self._cards]

    def _tell(self):
        for listener in list(self.listeners):
            listener(self)

    def _step(self, before):
        self._undo = [*self._undo, before][-self.LIMIT :]
        self._redo = []

    def _changed(self, before):
        if not self._depth:
            self._step(before)
        self._tell()

    @contextmanager
    def group(self):
        if not self._depth:
            self._start = self._copy()
        self._depth += 1
        try:
            yield self
        except BaseException:
            if self._depth == 1:
                self._cards = self._start
            raise
        else:
            if self._depth == 1 and self._start != self._cards:
                self._step(self._start)
        finally:
            self._depth -= 1

    def _swap(self, source, target):
        if self._depth:
            raise ValueError("Not inside a group")
        if not source:
            return False
        target.append(self._copy())
        self._cards = source.pop()
        self._tell()
        return True

    def undo(self):
        return self._swap(self._undo, self._redo)

    def redo(self):
        return self._swap(self._redo, self._undo)

    def add(self, name, tags=None):
        if any(card["name"] == name for card in self._cards):
            raise ValueError(f"{name} already exists")
        before = self._copy()
        self._cards.append({"name": name, "tags": list(tags or [])})
        self._changed(before)

    def rename(self, old, new):
        card = self._find(old)
        if old == new:
            return
        if any(other["name"] == new for other in self._cards):
            raise ValueError(f"{new} already exists")
        before = self._copy()
        card["name"] = new
        self._changed(before)

    def tag(self, name, tag):
        card = self._find(name)
        before = self._copy()
        card["tags"].append(tag)
        self._changed(before)

    def move(self, name, index):
        card = self._find(name)
        before = self._copy()
        self._cards.remove(card)
        self._cards.insert(index, card)
        if self._cards != before:
            self._changed(before)

    def remove(self, *names):
        before = self._copy()
        try:
            for name in names:
                self._cards.remove(self._find(name))
        except ValueError:
            self._cards = before
            raise
        self._changed(before)

    def snapshot(self):
        return [(card["name"], list(card["tags"])) for card in self._cards]
