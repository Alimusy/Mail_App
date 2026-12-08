"""Game names, misspellings and the business's own short codes, understood without anyone setting them up.

Keys are written the way people type them in a chat with spaces removed. Codes set in the app's Game codes
table still win over these."""
from .shorthand import norm

_NAMES = {
    "Mortal Kombat XL": ["mortalkombatxl", "mkxl", "mxl", "mkl"],
    "Mortal Kombat X": ["mortalkombatx", "mkx"],
    # "all" is a label the business uses as it is: allmk11 is All plus Mortal Kombat 11.
    "All": ["all"],
    "Mortal Kombat 11": ["mortalkombat11", "motalkombat11", "mk11"],
    "Mortal Kombat 1": ["mortalkombat1", "mortalkombatone"],
    "Mortal Kombat 1 Definitive Edition": ["mortalkombatonedefiniteedition", "mortalkombat1definitiveedition"],
    "EA Sports FC 24": ["fc24"],
    "EA Sports FC 25": ["fc25"],
    "EA Sports FC 26": ["fc26"],
    "EA Sports FC 27": ["fc27"],
    "FIFA 23": ["f23", "fifa23"],
    "eFootball PES 2021": ["pes21"],
    "GTA V": ["gta5", "gtav", "gta5ps5", "gt"],
    "GTA VI": ["gta6"],
    "Call of Duty Vanguard": ["callofdutyvanguard"],
    "Call of Duty Cold War": ["callofdutycoldwar", "callofdutycold", "cod"],
    "Call of Duty Black Ops III": ["callofdutyblackops3", "blackops3"],
    "Call of Duty Modern Warfare": ["callofdutymodernwarfare"],
    "Call of Duty Modern Warfare II": ["callofdutymodernwarfare2", "callofdutymodern2"],
    "Call of Duty Modern Warfare III": ["callofdutymodernwarfare3"],
    "Assassin's Creed Valhalla": ["assassinscreedvalhalla", "assasinscreedvalhalla", "assval", "ass"],
    "Assassin's Creed Mirage": ["assassinscreedmirage"],
    "Assassin's Creed Shadows": ["assassincreedshadow", "assassinscreedshadows"],
    "Watch Dogs Legion": ["watchdogslegion", "watl", "wat"],
    "Need for Speed Payback": ["needforspeedpayback", "nfspayback", "nfs"],
    "Need for Speed Unbound": ["needforspeedunbound"],
    "God of War": ["godofwar", "gw"],
    "God of War Ragnarok": ["godofwarragnarok"],
    "Marvel's Spider-Man 2": ["spiderman2"],
    "Marvel's Spider-Man: Miles Morales": ["spidermanmorales", "spidermanmilesmorales"],
    "Ghost of Yotei": ["ghostofyotei", "ghostof"],
    "Black Myth: Wukong": ["wukong", "blackmythwukong"],
    "Mafia: The Old Country": ["mafiaoldcountry", "mafiaoldcounty"],
    "Elden Ring": ["eldenring"],
    "Cyberpunk 2077": ["cyberpunk", "cyberpunk2077"],
    "Uncharted: Legacy of Thieves Collection": ["unchartedps5", "uncharted5ps5", "uncharted5", "unchartedps4both"],
    "Uncharted: The Lost Legacy": ["unchartedlostlegacy"],
    "The Last of Us Part I": ["lastofusps5", "lastofus1ps5"],
    "The Last of Us Part II": ["lastofus2ps5", "lou2"],
    "NBA 2K25": ["nba2k25"],
    "NBA 2K26": ["nba2k26"],
    "WWE 2K23": ["wwe23", "wwe2k23"],
    "WWE 2K25": ["wwe2k25"],
    "WWE 2K26": ["wwe2k26"],
    "Evil West": ["evilwest"],
    "Red Dead Redemption 2": ["reddeadredemption2", "rdr2"],
    "Far Cry 6": ["farcry6"],
    "The Callisto Protocol": ["calistoprotocol", "callistoprotocol"],
    "DIRT 5": ["dirt5"],
    "Resident Evil Requiem": ["residentevilrequiem"],
    "Resident Evil Village": ["residentevilvillage"],
    "EA Sports UFC 5": ["ufc5"],
    "Crash Team Racing Nitro-Fueled": ["ctr"],
    "Rise of the Ronin": ["ronin", "riseoftheronin"],
    "Split Fiction": ["splitfiction"],
    "It Takes Two": ["ittakestwo"],
    "A Way Out": ["awayout"],
    "Ninja Gaiden 2 Black": ["ninjagaiden2"],
    "Gotham Knights": ["gothamknights"],
    "Sifu": ["sifu"],
    "Injustice 2": ["injustice2"],
    # Special packs keep their names; the business knows what is in each.
    "Special Pack": ["specialpack", "specialpackage", "special"],
    "Special Pack 2": ["specialpack2"],
    "Special Pack 3": ["specialpack3"],
    "Special Pack 4": ["specialpack4"],
    "Special Pack 5": ["specialpack5"],
    "Special Pack 6": ["specialpack6"],
    "Special Pack 7": ["specialpack7"],
}

# Whole codes that were typed wrong, read as what they meant.
TYPOS = {
    "fgtmk11": "GTA V; Mortal Kombat 11",
    "fc2411": "EA Sports FC 24; Mortal Kombat 11",
    "fccfc26": "EA Sports FC 26",
}

# Your brother's own short codes, explained on 7 Dec 2026. "All" and the special packs stay as labels: he
# knows what is in them. Codes typed in the app's Game codes table still win over these.
_BROTHER = {
    "GTA V": ["gt"],
    "God of War": ["gw"],
    "All": ["all"],
    "Need for Speed Payback": ["nfs"],
    "Mortal Kombat X": ["mkx"],
    "Mortal Kombat XL": ["mkl", "mxl"],  # typos seen in the chat: gtmkl, gtmxl, allmxl
    "Call of Duty Cold War": ["cod"],
    "Assassin's Creed Valhalla": ["ass", "assval"],
    "Watch Dogs Legion": ["watl", "wat"],
    "Special Pack": ["specialpack", "specialpackage", "special"],
    "Special Pack 2": ["specialpack2"],
    "Special Pack 3": ["specialpack3"],
    "Special Pack 4": ["specialpack4"],
    "Special Pack 5": ["specialpack5"],
    "Special Pack 6": ["specialpack6"],
    "Special Pack 7": ["specialpack7"],
    "GTA V;Mortal Kombat 11": ["fgtmk11"],
    "EA Sports FC 24;Mortal Kombat 11": ["fc2411"],
    "EA Sports FC 26": ["fccfc26"],
}

KNOWN = {norm(k): name for name, keys in _NAMES.items() for k in keys}
KNOWN.update({norm(k): name for name, keys in _BROTHER.items() for k in keys})
KNOWN.update(TYPOS)
# Joining words people put between games: "god of war ragnarok and mortal kombat 1"
JOINERS = {"and": "", "plus": ""}


def all_names() -> list[str]:
    """Every single game name the app knows, for pickers."""
    return sorted({n for n in KNOWN.values() if ";" not in n}, key=str.lower)
