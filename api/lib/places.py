"""Supported destinations. Keys are stored on claims.destinations."""

PLACES: dict[str, dict] = {
    "jakarta": {"label": "Jakarta", "country": "ID", "province": "DKI Jakarta", "home": True},
    "batam": {"label": "Batam", "country": "ID", "province": "Kepulauan Riau"},
    "surabaya": {"label": "Surabaya", "country": "ID", "province": "Jawa Timur"},
    "denpasar": {"label": "Denpasar", "country": "ID", "province": "Bali"},
    "makassar": {"label": "Makassar", "country": "ID", "province": "Sulawesi Selatan"},
    "bandung": {"label": "Bandung", "country": "ID", "province": "Jawa Barat"},
    "semarang": {"label": "Semarang", "country": "ID", "province": "Jawa Tengah"},
    "medan": {"label": "Medan", "country": "ID", "province": "Sumatera Utara"},
    "singapore": {"label": "Singapore", "country": "SG", "province": None},
    "kuala_lumpur": {"label": "Kuala Lumpur", "country": "MY", "province": None},
}

COUNTRY_CURRENCY = {"ID": "IDR", "SG": "SGD", "MY": "MYR"}


def countries_for(destinations: list[str]) -> list[str]:
    out: list[str] = []
    for d in destinations:
        if d not in PLACES:
            raise ValueError(f"Unknown destination: {d}")
        c = PLACES[d]["country"]
        if c not in out:
            out.append(c)
    return out
