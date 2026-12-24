import math
import re
import sys

FUNCTIONS = {"sqrt", "min", "max"}


class CalcError(ValueError):
    def __init__(self, message, pos=0):
        super().__init__(message)
        self.pos = pos


class Calculator:
    def __init__(self):
        self.names = {"ans": 0}

    def run(self, text):
        old = sys.getrecursionlimit()
        sys.setrecursionlimit(max(old, 60000))
        try:
            value, name = self._line(text)
        except (OverflowError, ZeroDivisionError) as exc:
            raise CalcError(str(exc)) from None
        finally:
            sys.setrecursionlimit(old)
        if name:
            self.names[name] = value
        self.names["ans"] = value
        return value

    def _line(self, text):
        self.end = len(text)
        self.items = []
        self.at = 0
        i = 0
        while i < len(text):
            if text[i].isspace():
                i += 1
                continue
            found = re.compile(r"\d+\.\d+|\d+|\.\d+|[A-Za-z]+|[-+*/^%(),=]").match(text, i)
            if not found:
                self.items.append(("bad", text[i], i))
                break
            word = found.group()
            kind = "num" if word[0].isdigit() or word[0] == "." else "name" if word.isalpha() else word
            self.items.append((kind, word, i))
            i = found.end()
        name = None
        if len(self.items) > 1 and self.items[0][0] == "name" and self.items[1][0] == "=":
            name = self.items[0][1]
            if name == "ans" or name in FUNCTIONS:
                raise CalcError("reserved name", self.items[0][2])
            self.at = 2
        value = self._sum()
        if self.at < len(self.items):
            self._bad()
        return value, name

    def _kind(self):
        return self.items[self.at][0] if self.at < len(self.items) else None

    def _bad(self):
        raise CalcError("bad syntax", self.items[self.at][2] if self.at < len(self.items) else self.end)

    def _take(self, kind):
        if self._kind() != kind:
            self._bad()
        self.at += 1

    def _sum(self):
        value, _ = self._product()
        while self._kind() in ("+", "-"):
            sign = 1 if self._kind() == "+" else -1
            self.at += 1
            right, percent = self._product()
            value += sign * (value * right if percent else right)
        return value

    def _product(self):
        value, percent = self._joined()
        while self._kind() in ("*", "/"):
            times = self._kind() == "*"
            self.at += 1
            right, _ = self._joined()
            if not times and right == 0:
                raise CalcError("division by zero")
            value = value * right if times else value / right
            percent = False
        return value, percent

    def _joined(self):
        if self._kind() == "-":
            self.at += 1
            value, percent = self._joined()
            return -value, percent
        value, percent = self._power()
        while self._kind() in ("name", "("):
            right, _ = self._power()
            value, percent = value * right, False
        return value, percent

    def _power(self):
        value, percent = self._postfix()
        if self._kind() == "^":
            self.at += 1
            value, percent = value ** self._exponent(), False
            if isinstance(value, complex):
                raise CalcError("no real result")
        return value, percent

    def _exponent(self):
        if self._kind() == "-":
            self.at += 1
            return -self._exponent()
        return self._power()[0]

    def _postfix(self):
        value, percent = self._atom(), False
        while self._kind() == "%":
            self.at += 1
            value, percent = value / 100, True
        return value, percent

    def _atom(self):
        kind = self._kind()
        if kind not in ("num", "name", "("):
            self._bad()
        _, word, pos = self.items[self.at]
        self.at += 1
        if kind == "num":
            return float(word) if "." in word else int(word)
        if kind == "(":
            value = self._sum()
            self._take(")")
            return value
        if word not in FUNCTIONS:
            if word not in self.names:
                raise CalcError("unknown name", pos)
            return self.names[word]
        self._take("(")
        values = [self._sum()]
        while self._kind() == ",":
            self.at += 1
            values.append(self._sum())
        self._take(")")
        if word != "sqrt":
            return min(values) if word == "min" else max(values)
        if len(values) != 1 or values[0] < 0:
            raise CalcError("bad root", pos)
        return math.sqrt(values[0])
