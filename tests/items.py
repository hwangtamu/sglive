"""Names of real items that can be exchanged, by the kind they belong to. Many of them are much alike."""

from __future__ import annotations

from companion.wishes import TIERS


def _all(names: str, form: str = "{}") -> list[str]:
    return [form.format(name.strip()) for name in names.split(",")]


MOODS = _all(
    "Hatred, Woe, Greed, Contempt, Sorrow, Anger, Torment, Fear, Suffering, Rage, Wrath, Doubt, Loathing, Zeal, "
    "Anguish, Spite, Scorn, Envy, Misery, Dread"
)
SCARABS = {
    "Abyss": "Multitudes, Profound Depth",
    "Ambush": "Hidden Compartments, Potency, Discernment, Containment",
    "Anarchy": "Gigantification, Partnership",
    "Bestiary": "the Herd, Duplicating",
    "Betrayal": "the Allflame, Reinforcements, Perpetuation",
    "Beyond": "Haemophilia, Resurgence, the Invasion",
    "Blight": "the Blightheart, Blooming, Invigoration",
    "Breach": "the Dreamer, Lordship, Splintering, Snares, Resonant Cascade",
    "Cartography": "Escalation, Risk, Singularity, Corruption, the Multitude",
    "Delirium": "Mania, Paranoia, Neuroses, Delusions",
    "Divination": "the Cloister, Plenty, Pilfering",
    "Domination": "Apparitions, Evolution, Terrors",
    "Essence": "Ascent, Stability, Calcification, Adaptation",
    "Expedition": "Runefinding, Verisium Powder, the Skald, Archaeology",
    "Harbinger": "Obelisks, Discernment, Regency, Warhoards",
    "Harvest": "Doubling, Cornucopia",
    "Incursion": "Invasion, Champions, Timelines",
    "Legion": "Officers, Command, the Sekhema, Eternal Conflict",
    "Ritual": "Selectiveness, Wisps, Abundance",
    "Sulphite": "Greed, Fumes",
    "Titanic": "Treasures, Legend",
    "Torment": "Peculiarity, Release, Possession",
    "Ultimatum": "Bribing, Dueling, Catalysing, Inscription",
}
KINDS = {
    "精华": [f"{tier} Essence of {mood}" for tier in TIERS for mood in MOODS]
    + _all("Horror, Hysteria, Insanity, Delirium", "Essence of {}"),
    "圣甲虫": [f"{name} Scarab" for name in SCARABS]
    + [f"{name} Scarab of {more}" for name, of in SCARABS.items() for more in _all(of)]
    + _all(
        "Bloodlines, Nemeses, Preservation, Awakening, Tradition, Glittering, Pandemonium",
        "Horned Scarab of {}",
    ),
    "化石": _all(
        "Aberrant, Aetheric, Bloodstained, Bound, Corroded, Deft, Dense, Faceted, Fractured, Frigid, Fundamental, "
        "Gilded, Glyphic, Hollow, Jagged, Lucent, Metallic, Opulent, Prismatic, Pristine, Sanctified, Scorched, "
        "Serrated, Shuddering, Tangled",
        "{} Fossil",
    ),
    "共振器": _all("Primitive, Potent, Powerful, Prime", "{} Chaotic Resonator"),
    "圣油": _all(
        "Clear, Sepia, Amber, Verdant, Teal, Azure, Indigo, Violet, Crimson, Black, Opalescent, Silver, Golden, "
        "Tainted, Reflective",
        "{} Oil",
    ),
    "催化剂": _all(
        "Abrasive, Accelerating, Fertile, Imbued, Intrinsic, Noxious, Prismatic, Tempering, Turbulent, Unstable, "
        "Tainted",
        "{} Catalyst",
    ),
}
OTHERS = [
    *_all(
        "Alteration, Alchemy, Annulment, Augmentation, Binding, Chance, Fusing, Horizons, Regret, Scouring, "
        "Transmutation, Unmaking, Conflict, Dominance",
        "Orb of {}",
    ),
    *_all(
        "Chaos, Divine, Exalted, Regal, Vaal, Blessed, Sacred, Ancient, Veiled, Fracturing, Tempering, Tailoring, "
        "Chromatic, Instilling, Enkindling, Harbinger's, Jeweller's, Engineer's, Awakener's, Eldritch Chaos, "
        "Eldritch Exalted, Crusader's Exalted, Hunter's Exalted, Redeemer's Exalted, Warlord's Exalted",
        "{} Orb",
    ),
    *_all(
        "Fine, Singular, Thaumaturge's, Blacksmith's, Armoursmith's, Cartographer's, Jeweller's, Abyssal, Foreboding, "
        "Obscured, Whispering, Fragmented, Skittering, Fossilised, Portentous, Diviner's, Blighted, Timeless, Imperial, "
        "Amorphous",
        "{} Delirium Orb",
    ),
    *_all("Chaos, Exalted, Mirror, Regal, Alchemy, Alteration, Ancient", "{} Shard"),
    *_all("Karui, Maraketh, Eternal Empire, Templar, Vaal", "Timeless {} Splinter"),
    *_all("Xoph, Tul, Esh, Uul-Netol, Chayula", "Splinter of {}"),
    *_all("Xoph, Tul, Esh, Uul-Netol, Chayula", "{}'s Breachstone"),
    *_all("Dusk, Dawn, Noon, Midnight", "Sacrifice at {}"),
    *_all("Grief, Rage, Hope, Ignorance", "Mortal {}"),
    *_all(
        "the Hydra, the Phoenix, the Minotaur, the Chimera, Purification, Constriction, Eradication, Enslavement, "
        "Terror, Emptiness, Shape, Knowledge",
        "Fragment of {}",
    ),
    *_all("Lesser, Greater, Grand, Exceptional", "{} Eldritch Ember"),
    *_all("Lesser, Greater, Grand, Exceptional", "{} Eldritch Ichor"),
    *_all("Wild, Vivid, Primal, Sacred", "{} Crystallised Lifeforce"),
    *_all(
        "Avarice, Divination, Procurement, Proliferation, Scarabs",
        "Maven's Chisel of {}",
    ),
    *_all(
        "Gemcutter's Prism, Glassblower's Bauble, Armourer's Scrap, Blacksmith's Whetstone, Cartographer's Chisel, "
        "Mirror of Kalandra, Scroll of Wisdom, Portal Scroll, Stacked Deck, Rogue's Marker, Tainted Blessing"
    ),
]
REAL = [name for names in KINDS.values() for name in names] + OTHERS
