import re
import unicodedata


def slug(text):
    plain = unicodedata.normalize("NFKD", text).encode("ascii", "ignore").decode().lower()
    return "-".join(re.findall(r"[a-z0-9]+", plain))


def parse_size(text):
    scale = 10 if text.strip().lower().endswith("cm") else 1
    return tuple(int(n) * scale for n in re.findall(r"\d+", text))


def shipping(kg):
    return 450 if kg <= 2 else 700 if kg <= 5 else 1100


def order_total(items, kg):
    return sum(price * count for price, count in items) + shipping(kg)


def initials(name):
    return "".join(f"{word[0].upper()}." for word in name.split())
