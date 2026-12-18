"""Turns deal and shop titles into product keys, and says whether two of them are one product.

Pure functions: no database, no network. A missed find costs nothing and a wrong one costs money,
so every rule here leans to "no match": a title we cannot read with confidence has no key, and two
keys match only when brand, model, version, storage and size are all the same. See decision 011.
"""

import re
import unicodedata
from dataclasses import dataclass, field

# One brand per title. A product line names its brand when the title does not.
BRANDS = {
    "amazon": "amazon",
    "anker": "anker",
    "apple": "apple",
    "beats": "beats",
    "bose": "bose",
    "garmin": "garmin",
    "google": "google",
    "jbl": "jbl",
    "lg": "lg",
    "logitech": "logitech",
    "meta": "meta",
    "microsoft": "microsoft",
    "nintendo": "nintendo",
    "samsung": "samsung",
    "sony": "sony",
}
LINES = {
    "airpods": "apple",
    "ipad": "apple",
    "iphone": "apple",
    "macbook": "apple",
    "galaxy": "samsung",
    "playstation": "sony",
    "xbox": "microsoft",
    "kindle": "amazon",
    "echo": "amazon",
}

# Any of these means the title is not a new product we can resell, or not the product itself:
# accessories, bundles, used items, copies, and DealNews posts about many products.
NOT_A_PRODUCT = {
    "for",
    "para",
    "compatible",
    "tipo",
    "replica",
    "generico",
    "generic",
    "clone",
    "case",
    "funda",
    "estuche",
    "cover",
    "protector",
    "skin",
    "band",
    "strap",
    "correa",
    "charger",
    "cargador",
    "charging",
    "carga",
    "cable",
    "stand",
    "soporte",
    "stylus",
    "adapter",
    "adaptador",
    "dock",
    "docking",
    "mount",
    "replacement",
    "repuesto",
    "nibs",
    "renewed",
    "refurb",
    "refurbished",
    "reacondicionado",
    "usado",
    "used",
    "openbox",
    "bundle",
    "with",
    "pack",
    "kit",
    "deals",
    "sale",
    "subscription",
    "off",
    "at",
}

# Words that describe a product without telling two models apart, in English and Spanish:
# kinds of product, features, colors and filler words.
FILLER = {
    # kinds of product
    "audifono",
    "audifonos",
    "auriculares",
    "headphone",
    "headphones",
    "earbud",
    "earbuds",
    "headset",
    "bocina",
    "parlante",
    "altavoz",
    "speaker",
    "torre",
    "sonido",
    "celular",
    "smartphone",
    "phone",
    "telefono",
    "tablet",
    "smartwatch",
    "laptop",
    "consola",
    "console",
    "videojuego",
    "televisor",
    "tv",
    "control",
    "controller",
    # features
    "inalambrico",
    "inalambricos",
    "inalambrica",
    "wireless",
    "bluetooth",
    "bt",
    "true",
    "truly",
    "tws",
    "in",
    "on",
    "over",
    "ear",
    "noise",
    "cancelling",
    "canceling",
    "cancellation",
    "cancelacion",
    "activa",
    "active",
    "ruido",
    "anc",
    "portable",
    "portatil",
    "waterproof",
    "resistente",
    "agua",
    "cableado",
    "cableados",
    "wired",
    "deportivo",
    "gaming",
    "outdoor",
    "unlocked",
    "desbloqueado",
    "pantalla",
    "octa",
    "core",
    "camara",
    "trasera",
    "triple",
    "dual",
    "sim",
    "hd",
    "almacenamiento",
    "rom",
    "ram",
    "4g",
    "5g",
    "galaxy",
    "sam",
    "original",
    "premium",
    "nuevo",
    "new",
    "hi",
    "res",
    "pure",
    "bass",
    # colors
    "color",
    "negro",
    "negra",
    "blanco",
    "blanca",
    "blancos",
    "azul",
    "rojo",
    "roja",
    "plata",
    "gris",
    "turquesa",
    "morado",
    "verde",
    "rosa",
    "naranja",
    "dorado",
    "burgundy",
    "galactico",
    "cromado",
    "obscuro",
    "oscuro",
    "neon",
    "black",
    "white",
    "blue",
    "red",
    "silver",
    "gray",
    "grey",
    "green",
    "pink",
    "gold",
    "midnight",
    "starlight",
    # filler
    "de",
    "del",
    "la",
    "el",
    "los",
    "las",
    "y",
    "con",
    "en",
    "and",
    "the",
    "a",
    "of",
    "edition",
}

# Words that make one model a different version of another. Kept apart in the key.
VERSION_WORDS = {
    "pro",
    "max",
    "ultra",
    "plus",
    "mini",
    "lite",
    "classic",
    "air",
    "oled",
    "se",
    "fe",
    "slim",
    "solar",
    "tactical",
    "amoled",
    "lte",
    "wifi",
    "cellular",
    "gps",
    "fold",
    "flip",
}

PHONE_WORDS = {"celular", "smartphone", "phone", "telefono", "iphone"}
SAMSUNG_PHONE = re.compile(r"^[saz]\d{2}$")

# What kind of thing a title says it is. Two titles that both say, and disagree, never match:
# Bose QuietComfort earbuds are not Bose QuietComfort headphones. First match wins.
KINDS = (
    ("soundbar", re.compile(r"\b(?:soundbar|barra de sonido)\b")),
    ("earbuds", re.compile(r"\b(?:earbuds?|in[\s-]ear|tws|true wireless|truly wireless|buds)\b")),
    ("headphones", re.compile(r"\b(?:headphones?|headset|over[\s-]e+ar|on[\s-]ear)\b")),
    ("speaker", re.compile(r"\b(?:speaker|bocina|parlante|altavoz|torre de sonido)\b")),
    ("phone", re.compile(r"\b(?:celular|smartphone|phone)\b")),
    ("watch", re.compile(r"\b(?:smartwatch|reloj)\b")),
    ("controller", re.compile(r"\b(?:controller|control|gamepad)\b")),
    ("console", re.compile(r"\b(?:console|consola)\b")),
    ("tablet", re.compile(r"\btablet\b")),
    ("tv", re.compile(r"\b(?:tv|televisor|television)\b")),
    ("laptop", re.compile(r"\b(?:laptop|notebook)\b")),
)
ALIASES = (
    (re.compile(r"\bps([45])\b"), r"playstation \1"),
    (re.compile(r"\bopen box\b"), "openbox"),
)

# DealNews puts the offer after the product: "... for $90 + free shipping", "...: Up to 55% off".
OFFER = re.compile(r"\s*(?:\bfor\s+(?:from\s+)?\$|\bfor\s+from\b|:\s|\+\s*free shipping).*$")
GENERATION = (
    re.compile(r"\b(\d+)\s*(?:st|nd|rd|th)[\s-]*gen(?:eration)?\b"),
    re.compile(r"\b(\d+)\s*\.?\s*[aª°o]?\s*generacion\b"),
    re.compile(r"\bgen(?:eration)?\s*(\d+)\b"),
)
NOISE = (
    re.compile(r"\(\s*[\d.]+\s*cm\s*\)"),  # Siman repeats the screen in cm
    re.compile(r"\(?\b20[1-3]\d\b\)?"),  # model year
    re.compile(r"\bultra[\s-]portable\b"),
    re.compile(r"\bbluetooth\s*\d(?:\.\d)?\b"),
    re.compile(r"\b\d+(?:\.\d+)*\s*(?:canales|channels?)\b"),
    re.compile(r"\b[\d,]+\s*(?:watts?|w|mah|wh|mp|horas|hours)\b"),
    re.compile(r"\bip[x\d]\d\b"),
    re.compile(r"\b\d+\s*gb\s*(?:de\s+)?ram\b|\bram\s*\d+\s*gb\b"),
)
STORAGE = re.compile(r"\b(\d+)\s*(gb|tb)\b")
INCHES = re.compile(r"(\d+(?:\.\d+)?)(?:\s*\"|\s*''|\s*-?\s*inch(?:es)?\b|-in\b|\s*pulgadas?\b)")
MILLIMETRES = re.compile(r"\b(\d+)\s*mm\b")


@dataclass(frozen=True)
class ProductKey:
    """What must agree for a deal and a shop product to be the same thing."""

    brand: str
    model: str
    version: str
    storage: str | None
    size: str | None
    kind: str | None = field(default=None, compare=False)
    # Phones pay a flat shipping fee. Not part of the match: the model already says it.
    is_phone: bool = field(default=False, compare=False)

    @property
    def text(self) -> str:
        return "|".join([self.brand, self.model, self.version, self.storage or "", self.size or ""])


def _plain(title: str) -> str:
    """Lowercase, without accents, with typographic quotes made plain."""
    text = unicodedata.normalize("NFKD", title.replace("”", '"').replace("″", '"'))
    return "".join(c for c in text if not unicodedata.combining(c)).lower()


def _one(values: list[str]) -> tuple[bool, str | None]:
    """(clear, value): clear is False when a title names two different values."""
    found = set(values)
    if len(found) > 1:
        return False, None
    return True, found.pop() if found else None


def _number(text: str) -> str:
    """6.70 is 6.7, and 10 stays 10."""
    return text.rstrip("0").rstrip(".") if "." in text else text


def _tokens(text: str) -> list[str]:
    """Words, with hyphens inside model codes joined: "WH-1000XM6" is one word, "on-ear" two."""
    words: list[str] = []
    for chunk in re.findall(r"[a-z0-9]+(?:-[a-z0-9]+)*", text):
        parts = chunk.split("-")
        if len(parts) > 1 and any(c.isdigit() for c in chunk) and any(c.isalpha() for c in chunk):
            words.append("".join(parts))
        else:
            words.extend(parts)
    return words


def product_key(title: str) -> ProductKey | None:
    """The key of a deal or shop title, or None when the title is not clear enough to match."""
    text = OFFER.sub("", _plain(title))
    for pattern, alias in ALIASES:
        text = pattern.sub(alias, text)
    if "%" in text or "w/" in text or NOT_A_PRODUCT & set(re.findall(r"[a-z]+", text)):
        return None
    kind = next((name for name, pattern in KINDS if pattern.search(text)), None)
    for pattern in GENERATION:
        text = pattern.sub(r" \1 ", text)
    for pattern in NOISE:
        text = pattern.sub(" ", text)

    clear_storage, storage = _one([n + unit for n, unit in STORAGE.findall(text)])
    text = STORAGE.sub(" ", text)
    clear_inches, inches = _one([_number(n) + "in" for n in INCHES.findall(text)])
    text = INCHES.sub(" ", text)
    clear_mm, mm = _one([n + "mm" for n in MILLIMETRES.findall(text)])
    text = MILLIMETRES.sub(" ", text)
    if not (clear_storage and clear_inches and clear_mm) or (inches and mm):
        return None

    words = _tokens(text)
    brands = {BRANDS[w] for w in words if w in BRANDS} | {LINES[w] for w in words if w in LINES}
    if len(brands) != 1:
        return None
    brand = brands.pop()

    is_phone = bool(PHONE_WORDS & set(words)) or (
        brand == "samsung" and "tab" not in words and any(SAMSUNG_PHONE.match(w) for w in words)
    )
    rest = [w for w in words if w not in FILLER and w not in BRANDS]
    model = sorted({w for w in rest if w not in VERSION_WORDS})
    version = sorted({w for w in rest if w in VERSION_WORDS})
    # A product line alone ("Xbox controller") or a number alone does not say which product it is.
    if not model or all(w in LINES for w in rest) or all(w.isdigit() for w in rest):
        return None
    # A phone's model fixes its screen, and shops only sometimes write it.
    size = mm or (None if is_phone else inches)
    return ProductKey(brand, " ".join(model), " ".join(version), storage, size, kind, is_phone)


def same_product(a: ProductKey | None, b: ProductKey | None) -> bool:
    """True only when both titles were clear, every part of their keys agrees, and they do not
    say they are different kinds of product."""
    if a is None or b is None or a != b:
        return False
    return a.kind is None or b.kind is None or a.kind == b.kind
