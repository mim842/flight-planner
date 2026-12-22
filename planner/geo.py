"""Airports, cities, countries, airlines and time zones."""
from __future__ import annotations

import math
import re
import unicodedata
from datetime import datetime, timezone
from functools import lru_cache
from zoneinfo import ZoneInfo

import airportsdata

AIRPORTS: dict[str, dict] = airportsdata.load("IATA")

# Busiest airports first. Only used to put likely matches at the top of lists.
BUSY = """
ATL DFW DEN ORD LAX JFK LAS MCO MIA CLT SEA PHX EWR SFO IAH BOS MSP FLL LGA DTW PHL SLC BWI DCA SAN IAD TPA BNA AUS
MDW HNL DAL PDX STL RDU HOU SMF MSY SJC SNA MCI OAK SAT RSW CLE IND PIT CVG CMH DJT JAX BDL MKE OGG ONT BUR ABQ OMA
ANC MEM CHS RIC BUF OKC ELP TUS BOI YYZ YVR YUL YYC YEG YOW YHZ YWG MEX CUN GDL MTY SJD PVR TIJ PUJ SJU MBJ NAS HAV
PTY SJO LIR GUA SAL BOG MDE CTG LIM SCL EZE AEP GRU GIG CGH BSB SSA REC MVD ASU UIO GYE LHR CDG AMS FRA IST MAD BCN
MUC LGW FCO SAW ORY DUB ZRH CPH OSL ARN VIE LIS BRU STN MXP ATH MAN PMI DUS HAM BER WAW HEL GVA AGP PRG BUD EDI LTN
OTP NCE KEF LIN BGY LYS MRS TLS VCE NAP BLQ CIA CTA OPO ALC TFS LPA CGN STR LCY BHX GLA BRS KRK GDN SOF BEG ZAG RIX
VNO TLL SVO DME VKO LED SKG HER LCA MLA DXB DOH AUH JED RUH MED DMM SHJ KWI BAH MCT AMM BEY TLV CAI HRG SSH JNB CPT
DUR ADD NBO LOS ABV ACC CMN RAK ALG TUN DAR EBB KGL DSS ABJ MRU SEZ ZNZ HND NRT ICN GMP PEK PKX PVG SHA CAN SZX CTU
TFU CKG KMG XIY HGH HKG TPE TSA KHH SIN BKK DMK KUL CGK DPS SUB MNL CEB SGN HAN DAD HKT CNX KTI RGN KIX ITM FUK CTS
NGO OKA DEL BOM BLR HYD MAA CCU AMD COK GOI PNQ ISB KHI LHE PEW SKT MUX DAC CGP CMB KTM MLE TAS ALA NQZ GYD TBS EVN
SYD MEL BNE PER ADL OOL CNS AKL CHC WLG ZQN NAN PPT
""".split()
BUSY = [c for c in BUSY if c in AIRPORTS]
_RANK = {code: i for i, code in enumerate(BUSY)}

# City codes that cover several airports. Flight sites want the airports themselves.
METRO = {
    "NYC": ("JFK", "EWR", "LGA"), "LON": ("LHR", "LGW", "STN", "LTN", "LCY"), "PAR": ("CDG", "ORY"),
    "TYO": ("HND", "NRT"), "WAS": ("IAD", "DCA", "BWI"), "CHI": ("ORD", "MDW"), "MIL": ("MXP", "LIN", "BGY"),
    "ROM": ("FCO", "CIA"), "SEL": ("ICN", "GMP"), "OSA": ("KIX", "ITM"), "SAO": ("GRU", "CGH", "VCP"),
    "RIO": ("GIG", "SDU"), "BUE": ("EZE", "AEP"), "MOW": ("SVO", "DME", "VKO"), "STO": ("ARN", "BMA"),
    "BJS": ("PEK", "PKX"), "YTO": ("YYZ", "YTZ"), "YMQ": ("YUL",), "JKT": ("CGK",), "REK": ("KEF",),
    "BUH": ("OTP",), "TCI": ("TFS", "TFN"),
}
# Names people use that differ from the airport data.
CITY_ALIASES = {
    "new york": METRO["NYC"], "new york city": METRO["NYC"], "nyc": METRO["NYC"], "london": ("LHR", "LGW"),
    "paris": METRO["PAR"], "tokyo": METRO["TYO"], "washington": METRO["WAS"], "washington dc": METRO["WAS"],
    "chicago": METRO["CHI"], "milan": ("MXP", "LIN"), "rome": ("FCO",), "seoul": ("ICN",), "osaka": ("KIX",),
    "sao paulo": ("GRU",), "buenos aires": ("EZE",), "beijing": METRO["BJS"], "shanghai": ("PVG",),
    "houston": ("IAH",), "dallas": ("DFW",), "dallas fort worth": ("DFW",), "istanbul": ("IST",),
    "makkah": ("JED",), "mecca": ("JED",), "jeddah": ("JED",), "madinah": ("MED",), "medina": ("MED",),
    "medinah": ("MED",), "dubai": ("DXB",), "san francisco": ("SFO",), "los angeles": ("LAX",), "la": ("LAX",),
    "miami": ("MIA",), "toronto": ("YYZ",), "montreal": ("YUL",), "bali": ("DPS",), "goa": ("GOI",),
    "bangkok": ("BKK",), "kuala lumpur": ("KUL",), "taipei": ("TPE",), "stockholm": ("ARN",), "berlin": ("BER",),
    "manchester": ("MAN",), "melbourne": ("MEL",), "sydney": ("SYD",), "perth": ("PER",), "santiago": ("SCL",),
    "san jose": ("SJC",), "san juan": ("SJU",), "birmingham": ("BHX",), "barcelona": ("BCN",),
}

AIRLINES = {
    "AA": "American Airlines", "AC": "Air Canada", "AD": "Azul", "AF": "Air France", "AI": "Air India",
    "AK": "AirAsia", "AM": "Aeromexico", "AR": "Aerolineas Argentinas", "AS": "Alaska Airlines",
    "AT": "Royal Air Maroc", "AV": "Avianca", "AY": "Finnair", "AZ": "ITA Airways", "A3": "Aegean",
    "B6": "JetBlue", "BA": "British Airways", "BG": "Biman Bangladesh", "BI": "Royal Brunei", "BR": "EVA Air",
    "CA": "Air China", "CI": "China Airlines", "CM": "Copa Airlines", "CX": "Cathay Pacific",
    "CZ": "China Southern", "D7": "AirAsia X", "DE": "Condor", "DL": "Delta", "DY": "Norwegian",
    "EI": "Aer Lingus", "EK": "Emirates", "EN": "Air Dolomiti", "ET": "Ethiopian Airlines", "EW": "Eurowings",
    "EY": "Etihad", "F3": "flyadeal", "F9": "Frontier", "FI": "Icelandair", "FJ": "Fiji Airways",
    "FR": "Ryanair", "FZ": "flydubai", "G3": "Gol", "G4": "Allegiant", "G9": "Air Arabia", "GA": "Garuda",
    "GF": "Gulf Air", "HA": "Hawaiian Airlines", "HU": "Hainan Airlines", "HX": "Hong Kong Airlines",
    "IB": "Iberia", "J9": "Jazeera Airways", "JL": "Japan Airlines", "JQ": "Jetstar", "JU": "Air Serbia",
    "KE": "Korean Air", "KL": "KLM", "KQ": "Kenya Airways", "KU": "Kuwait Airways", "LA": "LATAM",
    "LH": "Lufthansa", "LO": "LOT Polish", "LX": "SWISS", "LY": "El Al", "MF": "XiamenAir",
    "MH": "Malaysia Airlines", "MS": "EgyptAir", "MU": "China Eastern", "NH": "ANA", "NK": "Spirit",
    "NZ": "Air New Zealand", "OS": "Austrian", "OZ": "Asiana", "PC": "Pegasus", "PK": "PIA",
    "PR": "Philippine Airlines", "PX": "Air Niugini", "QF": "Qantas", "QR": "Qatar Airways",
    "RJ": "Royal Jordanian", "SA": "South African Airways", "SK": "SAS", "SM": "Air Cairo",
    "SN": "Brussels Airlines", "SQ": "Singapore Airlines", "SU": "Aeroflot", "SV": "Saudia", "TG": "Thai Airways",
    "TK": "Turkish Airlines", "TN": "Air Tahiti Nui", "TP": "TAP Air Portugal", "TR": "Scoot", "TS": "Air Transat",
    "U2": "easyJet", "UA": "United", "UL": "SriLankan", "UX": "Air Europa", "VA": "Virgin Australia",
    "VF": "AJet", "VN": "Vietnam Airlines", "VS": "Virgin Atlantic", "VY": "Vueling", "W6": "Wizz Air",
    "WN": "Southwest", "WS": "WestJet", "WY": "Oman Air", "XY": "flynas", "Y4": "Volaris", "ZG": "ZIPAIR",
    "6E": "IndiGo", "7C": "Jeju Air",
}
_AIRLINE_BY_NAME = {name.lower(): code for code, name in AIRLINES.items()}
_AIRLINE_BY_NAME.update({
    "turkish": "TK", "qatar": "QR", "delta air lines": "DL", "united airlines": "UA", "american": "AA",
    "british": "BA", "singapore": "SQ", "saudi": "SV", "saudi arabian airlines": "SV", "all nippon airways": "NH",
    "etihad airways": "EY", "jetblue airways": "B6", "frontier airlines": "F9", "spirit airlines": "NK",
    "southwest airlines": "WN", "swiss": "LX", "swiss international air lines": "LX", "aer lingus": "EI",
    "alaska": "AS", "hawaiian": "HA", "air nz": "NZ", "cathay": "CX", "royal air maroc": "AT",
    "egypt air": "MS", "ethiopian": "ET", "virgin": "VS", "tap": "TP", "tap portugal": "TP", "lot": "LO",
    "malaysia": "MH", "vietnam": "VN", "thai": "TG", "korean": "KE", "japan": "JL", "eva": "BR",
})

COUNTRIES = dict(item.split(":", 1) for item in """
AE:United Arab Emirates|AF:Afghanistan|AL:Albania|AM:Armenia|AO:Angola|AR:Argentina|AT:Austria|AU:Australia|
AZ:Azerbaijan|BA:Bosnia and Herzegovina|BB:Barbados|BD:Bangladesh|BE:Belgium|BG:Bulgaria|BH:Bahrain|BN:Brunei|
BO:Bolivia|BR:Brazil|BS:Bahamas|BY:Belarus|CA:Canada|CD:DR Congo|CH:Switzerland|CI:Ivory Coast|CL:Chile|
CM:Cameroon|CN:China|CO:Colombia|CR:Costa Rica|CU:Cuba|CY:Cyprus|CZ:Czechia|DE:Germany|DJ:Djibouti|DK:Denmark|
DO:Dominican Republic|DZ:Algeria|EC:Ecuador|EE:Estonia|EG:Egypt|ES:Spain|ET:Ethiopia|FI:Finland|FJ:Fiji|FR:France|
GB:United Kingdom|GE:Georgia|GH:Ghana|GR:Greece|GT:Guatemala|HK:Hong Kong|HN:Honduras|HR:Croatia|HU:Hungary|
ID:Indonesia|IE:Ireland|IL:Israel|IN:India|IQ:Iraq|IR:Iran|IS:Iceland|IT:Italy|JM:Jamaica|JO:Jordan|JP:Japan|
KE:Kenya|KG:Kyrgyzstan|KH:Cambodia|KR:South Korea|KW:Kuwait|KZ:Kazakhstan|LA:Laos|LB:Lebanon|LK:Sri Lanka|
LT:Lithuania|LU:Luxembourg|LV:Latvia|LY:Libya|MA:Morocco|MD:Moldova|ME:Montenegro|MK:North Macedonia|MM:Myanmar|
MN:Mongolia|MO:Macau|MT:Malta|MU:Mauritius|MV:Maldives|MX:Mexico|MY:Malaysia|MZ:Mozambique|NA:Namibia|NG:Nigeria|
NI:Nicaragua|NL:Netherlands|NO:Norway|NP:Nepal|NZ:New Zealand|OM:Oman|PA:Panama|PE:Peru|PG:Papua New Guinea|
PH:Philippines|PK:Pakistan|PL:Poland|PR:Puerto Rico|PT:Portugal|PY:Paraguay|QA:Qatar|RO:Romania|RS:Serbia|
RU:Russia|RW:Rwanda|SA:Saudi Arabia|SC:Seychelles|SD:Sudan|SE:Sweden|SG:Singapore|SI:Slovenia|SK:Slovakia|
SN:Senegal|SO:Somalia|SV:El Salvador|SY:Syria|TH:Thailand|TJ:Tajikistan|TM:Turkmenistan|TN:Tunisia|TR:Turkey|
TT:Trinidad and Tobago|TW:Taiwan|TZ:Tanzania|UA:Ukraine|UG:Uganda|US:United States|UY:Uruguay|UZ:Uzbekistan|
VE:Venezuela|VN:Vietnam|YE:Yemen|ZA:South Africa|ZM:Zambia|ZW:Zimbabwe
""".replace("\n", "").strip("|").split("|"))
_COUNTRY_BY_NAME = {name.lower(): code for code, name in COUNTRIES.items()}
_COUNTRY_BY_NAME.update({"usa": "US", "uk": "GB", "uae": "AE", "england": "GB", "korea": "KR", "saudi": "SA"})


# The airport data often names the suburb an airport stands in. These are the cities people mean.
CITY_NAMES = dict(item.split(":") for item in """
MED:Madinah|JED:Jeddah|EWR:Newark|DFW:Dallas|CVG:Cincinnati|BDL:Hartford|OGG:Maui|STL:St. Louis|YYZ:Toronto|YVR:Vancouver|
YUL:Montreal|SJD:Los Cabos|PTY:Panama City|SAL:San Salvador|MDE:Medellin|EZE:Buenos Aires|GIG:Rio de Janeiro|FRA:Frankfurt|
IST:Istanbul|PMI:Palma de Mallorca|TLS:Toulouse|VCE:Venice|NAP:Naples|CIA:Rome|TFS:Tenerife|LPA:Gran Canaria|KRK:Krakow|
GDN:Gdansk|BEG:Belgrade|MLA:Malta|DMM:Dammam|DSS:Dakar|MRU:Mauritius|SEZ:Seychelles|ZNZ:Zanzibar|TFU:Chengdu|XIY:Xi'an|
TSA:Taipei|KHH:Kaohsiung|DPS:Bali|CEB:Cebu|SGN:Ho Chi Minh City|HAN:Hanoi|DAD:Da Nang|KTI:Phnom Penh|CTS:Sapporo|NGO:Nagoya|
OKA:Okinawa|GOI:Goa|MLE:Male
""".replace("\n", "").split("|"))


def _plain(text: str) -> str:
    """Lowercase, no accents, single spaces."""
    text = unicodedata.normalize("NFKD", str(text)).encode("ascii", "ignore").decode()
    return re.sub(r"[^a-z0-9]+", " ", text.lower()).strip()


@lru_cache(maxsize=1)
def _airports_by_city() -> dict[str, list[str]]:
    out: dict[str, list[str]] = {}
    for code, a in AIRPORTS.items():
        for name in {_plain(a["city"]), _plain(CITY_NAMES.get(code, a["city"]))}:
            out.setdefault(name, []).append(code)
    for codes in out.values():
        codes.sort(key=lambda c: _RANK.get(c, 9999))
    return out


def lookup_airports(text: str) -> tuple[str, ...]:
    """'jfk', 'NYC', 'Lisbon' or 'Chicago (ORD)' -> airport codes. Empty if unknown."""
    raw = str(text).strip()
    in_brackets = re.search(r"\(([A-Za-z]{3})\)", raw)
    code = (in_brackets.group(1) if in_brackets else raw).upper()
    if len(raw) == 3 and raw != code:                        # "Goa" is the city, "GOA" is Genoa's code
        places = [c for c in _airports_by_city().get(_plain(raw), []) if c in _RANK]
        if places:
            return tuple(places[:3])
    if code in AIRPORTS:
        return (code,)
    if code in METRO:
        return METRO[code]
    name = _plain(raw)
    if name in CITY_ALIASES:
        return CITY_ALIASES[name]
    name = re.sub(r" (international )?airport$", "", name)
    codes = _airports_by_city().get(name, [])
    known = [c for c in codes if c in _RANK]
    main = [c for c in codes if "international" in AIRPORTS[c]["name"].lower()]
    if codes:
        return tuple(known[:3] or main[:1] or (codes if len(codes) == 1 else []))
    by_name = [c for c in BUSY if len(name) > 3 and f" {name} " in f" {_plain(AIRPORTS[c]['name'])} "]      # "Heathrow"
    return tuple(by_name[:1])


def lookup_airline(text: str) -> str | None:
    raw = str(text).strip()
    code = raw.upper()
    if re.fullmatch(r"[A-Z0-9]{2}", code) and not code.isdigit():
        return code
    name = _plain(raw)
    return _AIRLINE_BY_NAME.get(name) or _AIRLINE_BY_NAME.get(re.sub(r" (airlines?|airways|air lines)$", "", name))


def lookup_country(text: str) -> str | None:
    raw = str(text).strip()
    return raw.upper() if raw.upper() in COUNTRIES else _COUNTRY_BY_NAME.get(raw.lower())


def airline_name(code: str) -> str:
    return AIRLINES.get(code, code)


def city(code: str) -> str:
    """City for an airport, using the spelling people expect."""
    a = AIRPORTS.get(code)
    return CITY_NAMES.get(code) or (a["city"] if a else code) or code


def airport_label(code: str) -> str:
    a = AIRPORTS.get(code)
    if not a:
        return code
    return f"{code} · {city(code)}, {COUNTRIES.get(a['country'], a['country'])} ({a['name']})"


@lru_cache(maxsize=1)
def airport_options() -> list[str]:
    """All airport codes, busiest first, then by city."""
    return sorted(AIRPORTS, key=lambda c: (_RANK.get(c, 9999), AIRPORTS[c]["city"], c))


def country_of(code: str) -> str:
    return AIRPORTS.get(code, {}).get("country", "")


# Airports with no long-haul flights, and how people say them. "New York to Tokyo" shouldn't search LaGuardia.
SHORT_HAUL = {"HOU": "hobby", "DAL": "love field", "LGA": "laguardia", "DCA": "reagan", "MDW": "midway", "SNA": "orange county",
              "BUR": "burbank", "ONT": "ontario", "LCY": "city airport", "CGH": "congonhas", "SDU": "santos dumont"}
LONG_HAUL_KM = 5500


def distance_km(a: str, b: str) -> float | None:
    if a not in AIRPORTS or b not in AIRPORTS:
        return None
    la1, lo1, la2, lo2 = (math.radians(AIRPORTS[x][k]) for x in (a, b) for k in ("lat", "lon"))
    h = math.sin((la2 - la1) / 2) ** 2 + math.cos(la1) * math.cos(la2) * math.sin((lo2 - lo1) / 2) ** 2
    return 6371 * 2 * math.asin(math.sqrt(h))


def same_place(a: str, b: str) -> bool:
    """The same airport, or two airports serving one city (JFK and LGA)."""
    if a == b:
        return True
    d = distance_km(a, b)
    return d is not None and d <= 90


def to_utc(local: datetime, code: str) -> datetime | None:
    tz = AIRPORTS.get(code, {}).get("tz")
    return local.replace(tzinfo=ZoneInfo(tz)).astimezone(timezone.utc) if tz else None


def elapsed_minutes(dep: datetime, dep_code: str, arr: datetime, arr_code: str) -> int | None:
    """Real time between two local clock times at different airports."""
    a, b = to_utc(dep, dep_code), to_utc(arr, arr_code)
    return round((b - a).total_seconds() / 60) if a and b else None


def arrival_day_offsets(origin: str, dest: str, on: datetime, max_stops: int = 2) -> list[int]:
    """
    How many calendar days after leaving do you usually land? Los Angeles to Sydney is 2, a domestic hop is 0.
    Estimated from distance and time zones, so "3 full days there" can be turned into dates to search.
    """
    km = distance_km(origin, dest)
    here, there = to_utc(on, origin), to_utc(on, dest)
    if km is None or here is None or there is None:
        return [0, 1]
    shift = (here - there).total_seconds() / 3600          # hours the destination clock is ahead
    fast = km / 850 + 0.7
    durations = [fast, fast * 1.15 + 2.5, fast * 1.25 + 6][: max(1, min(max_stops, 2) + 1)]
    landed = [math.floor((hour + d + shift) / 24) for hour in range(6, 24) for d in durations]
    usual = [k for k in sorted(set(landed)) if landed.count(k) / len(landed) >= 0.25]
    return usual or [max(set(landed), key=landed.count)]
