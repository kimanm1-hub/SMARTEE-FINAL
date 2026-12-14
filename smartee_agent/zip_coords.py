"""
zip_coords.py

Approximate center coordinates for every Clark County, Nevada ZIP code, used by
matching_engine.py to estimate real driving distance between a tutor's base
ZIP code(s) and a family's neighborhood or ZIP code.

GENERATED data (not hand-typed): taken from the open-source `zipcodes` Python
package's bundled US ZIP table, filtered to Nevada / Clark County. These are
ZIP-area centers, not street addresses -- good enough to tell "10 minutes away"
from "other side of the valley", the same level of precision the existing
NEIGHBORHOOD_COORDS table already works at. Static on purpose: no runtime
dependency and no network call.
"""

ZIP_COORDS = {
    "88901": (36.04, -114.9835),  # The Lakes
    "88905": (36.04, -114.9835),  # The Lakes
    "89002": (36.0008, -114.9588),  # Henderson
    "89004": (36.0464, -115.4039),  # Blue Diamond
    "89005": (35.9727, -114.8344),  # Boulder City
    "89006": (35.9279, -114.9721),  # Boulder City
    "89007": (36.7684, -114.1281),  # Bunkerville
    "89009": (36.0394, -114.9813),  # Henderson
    "89011": (36.1264, -114.9612),  # Henderson
    "89012": (36.0085, -115.04),  # Henderson
    "89014": (36.0564, -115.078),  # Henderson
    "89015": (36.0357, -114.9718),  # Henderson
    "89016": (35.9279, -114.9721),  # Henderson
    "89018": (36.5697, -115.6706),  # Indian Springs
    "89019": (35.7368, -115.5405),  # Jean
    "89021": (36.5935, -114.4683),  # Logandale
    "89024": (36.8101, -114.0722),  # Mesquite
    "89025": (36.6916, -114.6514),  # Moapa
    "89026": (35.7789, -115.3239),  # Jean
    "89027": (36.8113, -114.1235),  # Mesquite
    "89028": (35.1604, -114.7464),  # Laughlin
    "89029": (35.1321, -114.6368),  # Laughlin
    "89030": (36.2115, -115.1241),  # North Las Vegas
    "89031": (36.2589, -115.1718),  # North Las Vegas
    "89032": (36.218, -115.1709),  # North Las Vegas
    "89033": (36.2845, -115.1345),  # North Las Vegas
    "89034": (36.809, -114.0591),  # Mesquite
    "89036": (36.1989, -115.1175),  # North Las Vegas
    "89037": (36.54, -114.44),  # Coyote Springs
    "89039": (35.2522, -114.8714),  # Cal Nev Ari
    "89040": (36.5703, -114.4732),  # Overton
    "89044": (35.9403, -115.0973),  # Henderson
    "89046": (35.5132, -114.8866),  # Searchlight
    "89052": (35.9878, -115.1167),  # Henderson
    "89053": (35.9279, -114.9721),  # Henderson
    "89054": (35.935, -115.2058),  # Sloan
    "89070": (36.5697, -115.6706),  # Indian Springs
    "89074": (36.0384, -115.0857),  # Henderson
    "89077": (36.0397, -114.9819),  # Henderson
    "89081": (36.2583, -115.1068),  # North Las Vegas
    "89084": (36.2815, -115.1482),  # North Las Vegas
    "89085": (36.3097, -115.1981),  # North Las Vegas
    "89086": (36.2809, -115.1349),  # North Las Vegas
    "89087": (36.2204, -115.1458),  # North Las Vegas
    "89101": (36.1721, -115.1224),  # Las Vegas
    "89102": (36.1433, -115.2004),  # Las Vegas
    "89103": (36.1149, -115.2161),  # Las Vegas
    "89104": (36.152, -115.1092),  # Las Vegas
    "89105": (36.086, -115.1471),  # Las Vegas
    "89106": (36.1847, -115.1617),  # Las Vegas
    "89107": (36.1705, -115.2176),  # Las Vegas
    "89108": (36.2044, -115.2233),  # Las Vegas
    "89109": (36.126, -115.1454),  # Las Vegas
    "89110": (36.173, -115.0669),  # Las Vegas
    "89111": (36.175, -115.1372),  # Las Vegas
    "89112": (36.1578, -115.0256),  # Las Vegas
    "89113": (36.0854, -115.2566),  # Las Vegas
    "89114": (36.0113, -115.1015),  # Las Vegas
    "89115": (36.2158, -115.0671),  # Las Vegas
    "89116": (36.175, -115.1372),  # Las Vegas
    "89117": (36.1302, -115.2755),  # Las Vegas
    "89118": (36.0811, -115.2169),  # Las Vegas
    "89119": (36.1008, -115.1365),  # Las Vegas
    "89120": (36.0914, -115.0885),  # Las Vegas
    "89121": (36.1232, -115.0902),  # Las Vegas
    "89122": (36.1205, -115.0523),  # Las Vegas
    "89123": (36.0383, -115.1462),  # Las Vegas
    "89124": (36.4257, -115.4809),  # Las Vegas
    "89125": (36.2235, -115.2655),  # Las Vegas
    "89126": (36.175, -115.1372),  # Las Vegas
    "89127": (36.175, -115.1372),  # Las Vegas
    "89128": (36.1968, -115.2644),  # Las Vegas
    "89129": (36.245, -115.2743),  # Las Vegas
    "89130": (36.2471, -115.221),  # Las Vegas
    "89131": (36.2956, -115.2419),  # Las Vegas
    "89132": (36.019, -115.1519),  # Las Vegas
    "89133": (36.175, -115.1372),  # Las Vegas
    "89134": (36.2092, -115.2941),  # Las Vegas
    "89135": (36.1378, -115.3261),  # Las Vegas
    "89136": (36.1753, -115.1364),  # Las Vegas
    "89137": (36.175, -115.1372),  # Las Vegas
    "89138": (36.1666, -115.3613),  # Las Vegas
    "89139": (36.0129, -115.2118),  # Las Vegas
    "89140": (36.086, -115.1471),  # Las Vegas
    "89141": (36.0104, -115.2073),  # Las Vegas
    "89142": (36.148, -115.0404),  # Las Vegas
    "89143": (36.3223, -115.2932),  # Las Vegas
    "89144": (36.1781, -115.3183),  # Las Vegas
    "89145": (36.1693, -115.2828),  # Las Vegas
    "89146": (36.1424, -115.2242),  # Las Vegas
    "89147": (36.1128, -115.2801),  # Las Vegas
    "89148": (36.0588, -115.3104),  # Las Vegas
    "89149": (36.2765, -115.2885),  # Las Vegas
    "89150": (36.175, -115.1372),  # Las Vegas
    "89151": (36.175, -115.1372),  # Las Vegas
    "89152": (36.175, -115.1372),  # Las Vegas
    "89153": (36.175, -115.1372),  # Las Vegas
    "89154": (36.175, -115.1372),  # Las Vegas
    "89155": (36.175, -115.1372),  # Las Vegas
    "89156": (36.2034, -115.0364),  # Las Vegas
    "89157": (36.175, -115.1372),  # Las Vegas
    "89158": (36.175, -115.1372),  # Las Vegas
    "89159": (36.175, -115.1372),  # Las Vegas
    "89160": (36.175, -115.1372),  # Las Vegas
    "89161": (36.0004, -115.3639),  # Las Vegas
    "89162": (36.1725, -115.1414),  # Las Vegas
    "89163": (36.1753, -115.1364),  # The Lakes
    "89164": (36.175, -115.1372),  # Las Vegas
    "89165": (36.3302, -115.3257),  # Las Vegas
    "89166": (36.3265, -115.3398),  # Las Vegas
    "89169": (36.1234, -115.1429),  # Las Vegas
    "89170": (36.175, -115.1372),  # Las Vegas
    "89173": (36.175, -115.1372),  # Las Vegas
    "89177": (36.175, -115.1372),  # Las Vegas
    "89178": (35.9977, -115.2861),  # Las Vegas
    "89179": (36.2542, -115.5269),  # Las Vegas
    "89180": (36.175, -115.1372),  # Las Vegas
    "89183": (35.9959, -115.1576),  # Las Vegas
    "89185": (36.175, -115.1372),  # Las Vegas
    "89191": (36.2436, -114.9904),  # Nellis AFB
    "89193": (36.175, -115.1372),  # Las Vegas
    "89195": (36.175, -115.1372),  # Las Vegas
    "89199": (36.175, -115.1372),  # Las Vegas
}
