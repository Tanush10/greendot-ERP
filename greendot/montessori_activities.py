# Copyright (c) 2026, Green Dot International School
# For license information, please see license.txt
"""The activities on Green Dot Montessori's Observational Progress Report, as in the school's Word
template (Observational_Report_Interactive_v2.docx), in its order and colours.

Each activity's tick-boxes are saved under a key made from its section and its wording
("sensorial/color-tablets/a"). Rewording an activity changes its key, so ticks already saved for it
would no longer show: when the wording changes, keep the old key with key="...".
"""

import re

PRESENTED, MEMORY, MASTERED = "p", "m", "h"
COLUMN_LABELS = {PRESENTED: "Presented", MEMORY: "Memory Exercise", MASTERED: "Has Mastered"}
KEY = {
	PRESENTED: "The guide has introduced the activity to the child.",
	MEMORY: "Sensorial only: the child has done the memory game with this material.",
	MASTERED: "The child does the activity independently and with confidence.",
}
FOOTNOTE = (
	"This report is an observational record based on Montessori principles. It reflects the child's "
	"exposure, interest, and mastery of activities rather than grades or marks."
)
TITLE = "Observational Progress Report"
TAGLINE = "A Montessori record of each child's exposure, interest and mastery"

# Teacher's notes come after these sections, covering the sections since the last notes.
NOTES = {
	"movement": ("practical", "Practical Life"),
	"sensorial": ("sensorial", "Sensorial"),
	"language": ("language", "Language"),
	"arithmetic": ("arithmetic", "Arithmetic"),
}


def item(label, *parts, key=None, heading=False):
	return {"label": label, "parts": list(parts), "key": key, "heading": heading}


SECTIONS = [
	{
		"key": "prelim",
		"title": "Preliminary Activities",
		"color": "#B07800",
		"light": "#FFF4D6",
		"line": "#E9D9B8",
		"items": [
			item("Puzzles"),
			item("Stringing Beads"),
			item("Sorting Rings"),
			item("Stacking Bowls"),
			item("Pairing Pictures"),
			item("Fixing Clothes Pegs"),
			item("Cutting Paper"),
		],
	},
	{
		"key": "practical",
		"title": "Exercises of Practical Life",
		"color": "#04773C",
		"light": "#E4F2E8",
		"line": "#B9D9C8",
		"items": [
			item("How to roll a mat"),
			item("How to unroll a mat"),
			item("How to put things down"),
			item("How to hold and lift things"),
			item("How to carry things"),
			item("How to offer things"),
			item("Cutting cucumber"),
			item("Grating carrots"),
			item("Rangoli"),
			item("Pounding activity"),
			item("Acts of grace and courtesy"),
			item("Folding napkins"),
			item("Folding a duster for display"),
			item("Folding a duster for use"),
			item("How to roll an oil cloth"),
			item("How to unroll an oil cloth"),
			item("Spooning grains"),
			item("Pouring grains"),
			item("Pouring liquids"),
			item("Weaving frame"),
		],
	},
	{
		"key": "environment",
		"title": "Care of Environment",
		"color": "#0E8A87",
		"light": "#DDF2F0",
		"line": "#BCDEDD",
		"items": [
			item("Use of dustpan and brush"),
			item("Dusting / Sweeping / Mopping"),
			item("Polishing Brass"),
		],
	},
	{
		"key": "self",
		"title": "Care of Self Exercises",
		"color": "#D9603F",
		"light": "#FBE7E0",
		"line": "#F4D2C9",
		"items": [
			item("Zip frame"),
			item("Press button frame"),
			item("Big button frame"),
			item("Hooks and eye frame"),
			item("Small button frame"),
			item("Buckle frame"),
			item("Bow frame"),
			item("Lace frame"),
			item("Washing hands"),
		],
	},
	{
		"key": "movement",
		"title": "Control of Movement",
		"color": "#2B7BC4",
		"light": "#E2EEF9",
		"line": "#C4DAEE",
		"notes_color": "#04773C",
		"notes_light": "#F7FBF8",
		"items": [item("Walking on the line"), item("Silence activity")],
	},
	{
		"key": "sensorial",
		"title": "Sensorial Activities",
		"color": "#CF4C83",
		"light": "#FAE4EE",
		"line": "#F2CDDC",
		"notes_light": "#FFFAFC",
		"memory": True,
		"items": [
			item("Cylinder Blocks"),
			item("Pink Tower"),
			item("Brown Stairs"),
			item("Long Rods"),
			item("Color Tablets", "Pairing", "Recognition", "Grading"),
			item(
				"Tactile Material",
				"Touch Boards",
				"Touch Tablets / Pairing",
				"Touch Tablets / Grading",
				"Fabrics / Pairing",
			),
			item("Noise boxes / Pairing"),
			item("Noise boxes / Grading"),
			item("Geometrical Cabinet / Presentation Tray"),
			item("Geometrical Insets and Cards"),
			item("Constructive Triangles"),
			item("Geometrical Solids"),
			item("Stereognostic Bags"),
			item("Colored Cylinders"),
			item("Baric Tablets"),
			item("Drawing Insets"),
			item("Binomial Cube"),
			item("Binomial Square"),
			item("Trinomial Cube"),
			item("Trinomial Square"),
			item("Decanomial Square"),
		],
	},
	{
		"key": "language",
		"title": "Language",
		"color": "#7A4FB0",
		"light": "#EEE6F7",
		"line": "#DACEE9",
		"heading_light": "#E2D8EE",
		"notes_light": "#FBF9FE",
		"items": [
			item("Enrichment of Vocabulary"),
			item("Object box"),
			item("Sandpaper letters"),
			item("Movable Alphabets (Cursive)"),
			item("Vowel boxes"),
			item("Hindi / Kannada sandpaper letters"),
			item("Orthographic difficulties"),
			item("Small box of Movable Alphabet (Print)"),
			item("Reading"),
			item("Sight words"),
			item(
				"Writing",
				"Strokes",
				"Cursive letters",
				"Cursive words",
				"Sentences",
				"Short notes",
				"Descriptive Writing",
			),
			item(
				"Grammar",
				"Noun",
				"Verb",
				"Punctuation and capitalization",
				"Genders",
				"Tenses",
				"Rhyming words",
				"Adjective",
				"Adverbs",
				"Pronouns",
				"Articles",
				heading=True,
			),
		],
	},
	{
		"key": "arithmetic",
		"title": "Arithmetic",
		"color": "#3F51A8",
		"light": "#E6E9F7",
		"line": "#C9CEE7",
		"notes_light": "#F9FAFE",
		"items": [
			item("Number rods"),
			item("Sandpaper numbers"),
			item("Number rods and cards"),
			item("Spindle boxes"),
			item("Zero activity"),
			item("Chit game"),
			item("Cards and counters"),
			item("Even and odd"),
			item("Writing numbers"),
			item("Special Exercises with number rods"),
			item(
				"Decimal system",
				"Golden beads (Quantity)",
				"Decimal Cards (Symbol)",
				"Change game (Unit to 10s, 10s to 100, 100s to 1000)",
				"Addition",
				"Subtraction",
				"Multiplication",
				"Division",
			),
			item("Traditional Names / 11 – 19"),  # noqa: RUF001 (the template's dashes)
			item("Seguin board – 1 & colored bead bars"),  # noqa: RUF001 (the template's dashes)
			item("Traditional names / 10 – 90"),  # noqa: RUF001 (the template's dashes)
			item("Traditional names / 21 – 99"),  # noqa: RUF001 (the template's dashes)
			item("Seguin board – 2"),  # noqa: RUF001 (the template's dashes)
			item("Short bead chains"),
			item("Short bead chains and arrows"),
			item("Square numbers"),
			item("Addition strip board"),
			item("Addition snake game"),
			item("Subtraction strip board"),
			item("Subtraction snake game"),
			item("Multiplication colored bead bars"),
			item("Multiplication board"),
			item("Unit division board"),
			item("Stamp game / addition"),
			item("Stamp game / subtraction"),
			item("Stamp game / multiplication"),
			item("Stamp game / division"),
			item("Dot game"),
			item("Addition with tracing paper"),
			item("Addition on paper"),
			item("Subtraction on paper"),
			item("Short bead frame"),
		],
	},
	{
		"key": "cultural",
		"title": "Cultural Activities",
		"subtitle": "Science · Geography · Art · Music",
		"color": "#5E9A2E",
		"light": "#EBF4E1",
		"line": "#D2E3C4",
		"items": [
			item("Botany cards and insets"),
			item("Introduction to Land, water and air"),
			item("Mapping of the hand"),
			item("Mapping of the body"),
			item("Mapping of the classroom"),
			item("Directions"),
			item("Land and water globe"),
			item("Continent's globe"),
			item("Puzzle maps", "World", "Asia", "India", "Karnataka"),
			item("Land and water forms"),
		],
	},
]

# Written parts, after the activities: (field on the report, banner, title, colour)
WRITTEN = [
	("art_music_stories", "art", "Art, Music & Stories", "#D9603F", "observations on art, music and stories"),
	(
		"general_remarks",
		"remarks",
		"General Remarks",
		"#04773C",
		"general remarks about the child's progress",
	),
]
SIGNATURES = ("Adults in charge", "Academic Co-ordinator", "Principal")


def slug(text) -> str:
	return re.sub(r"[^a-z0-9]+", "-", text.lower().replace("'", "")).strip("-")


def rows(section) -> list[dict]:
	"""A section's table rows in order: activities, and the lettered parts under some of them.
	`key` is None for a heading row without tick-boxes (Grammar)."""
	out = []
	for it in section["items"]:
		key = it["key"] or f"{section['key']}/{slug(it['label'])}"
		out.append({"key": None if it["heading"] else key, "label": it["label"], "letter": None})
		for n, part in enumerate(it["parts"]):
			out.append({"key": f"{key}/{chr(97 + n)}", "label": part, "letter": chr(65 + n)})
	return out


def columns(section) -> list[str]:
	return [PRESENTED, MEMORY, MASTERED] if section.get("memory") else [PRESENTED, MASTERED]


def layout() -> list[dict]:
	"""Everything the entry page and the printed report need, as plain data."""
	return [
		{
			"key": s["key"],
			"title": s["title"],
			"subtitle": s.get("subtitle"),
			"color": s["color"],
			"light": s["light"],
			"line": s["line"],
			"heading_light": s.get("heading_light", s["line"]),
			"columns": columns(s),
			"rows": rows(s),
			"notes": NOTES.get(s["key"]),
			"notes_color": s.get("notes_color", s["color"]),
			"notes_light": s.get("notes_light", "#FFFFFF"),
		}
		for s in SECTIONS
	]


def all_keys() -> dict:
	"""{key: the columns it may have}"""
	return {r["key"]: set(columns(s)) for s in SECTIONS for r in rows(s) if r["key"]}


def count() -> int:
	return len(all_keys())
