"""
Build Script for Irregular Verbs Flashcards Web App
Scans data/ for arbitrary JSON files, auto-detects their schema,
reads logo from logo/, merges config, and injects into template.html.
Outputs to dist/index.html AND ./index.html.
"""

import base64
import json
import os
import re
import sys
from pathlib import Path

BASE_DIR = Path(__file__).resolve().parent
DATA_DIR = BASE_DIR / "data"
LOGO_DIR = BASE_DIR / "logo"
TEMPLATE_PATH = BASE_DIR / "template.html"
CONFIG_PATH = BASE_DIR / "config.json"
DIST_DIR = BASE_DIR / "dist"
DIST_OUTPUT_PATH = DIST_DIR / "index.html"
ROOT_OUTPUT_PATH = BASE_DIR / "index.html"


def load_json_file(file_path: Path):
    try:
        with open(file_path, "r", encoding="utf-8") as f:
            return json.load(f)
    except Exception as e:
        print(f"[!] Error reading {file_path.name}: {e}")
        return None


def detect_json_type(data):
    """Detect the role of JSON data based on its structure."""
    if isinstance(data, list) and data:
        first_item = data[0]
        if isinstance(first_item, dict):
            card_keys = {
                "base", "past", "pp", "fa", "front", "back", "term",
                "translation", "primary", "items", "card_id", "cols",
            }
            if any(k in first_item for k in card_keys):
                return "cards"
            quiz_keys = {"question", "options", "answer", "type"}
            if any(k in first_item for k in quiz_keys):
                return "quiz_list"

    if isinstance(data, dict):
        if "cards" in data or "deck_meta" in data:
            return "cards_dict"
        if any(level in data for level in ("easy", "medium", "hard")):
            return "quiz_structured"
        if any(k in data for k in ("boxes", "intervals", "challenges")):
            return "leitner"
    return "unknown"


def collect_data(data_dir=None):
    if data_dir is None:
        data_dir = BASE_DIR / "data"
    elif isinstance(data_dir, str):
        data_dir = Path(data_dir)

    collected = {
        "cards": [],
        "quiz": {"easy": [], "medium": [], "hard": []},
        "leitner": None,
        "custom_config": {},
        "file_configs": {},
        "phonetics_loaded": False,
        "phonetics_merged": 0,
        "skipped_files": [],
    }

    if not data_dir.exists():
        print(f"Directory not found: {data_dir}")
        return collected

    json_files = list(data_dir.glob("*.json"))
    if not json_files:
        print("No JSON files found.")
        return collected

    print(f"Scanning {len(json_files)} JSON files in {data_dir.name}/ ...")

    def normalize_cards(raw_cards):
        normalized = []
        for card in raw_cards:
            if not isinstance(card, dict):
                continue
            if "items" in card:
                group_title = card.get("title", "")
                items = card.get("items", [])
                if not isinstance(items, list):
                    continue
                for item in items:
                    if not isinstance(item, dict):
                        continue
                    cols = item.get("cols", [])
                    if not isinstance(cols, list):
                        cols = []
                    normalized.append({
                        "id": item.get("id", str(len(normalized) + 1)),
                        "base": cols[0] if len(cols) > 0 else item.get("front", ""),
                        "past": cols[1] if len(cols) > 1 else "",
                        "pp": cols[2] if len(cols) > 2 else "",
                        "fa": cols[3] if len(cols) > 3 else item.get("back", ""),
                        "group": group_title,
                        "ipa": item.get("ipa", ""),
                        "note": item.get("note", ""),
                    })
            else:
                # Preserve existing fields while supplying the standard card keys.
                item = dict(card)
                item.setdefault("id", item.get("card_id", str(len(normalized) + 1)))
                item.setdefault("base", item.get("front", item.get("term", "")))
                item.setdefault("past", "")
                item.setdefault("pp", "")
                item.setdefault("fa", item.get("back", item.get("translation", "")))
                item.setdefault("group", item.get("title", ""))
                item.setdefault("ipa", "")
                item.setdefault("note", "")
                normalized.append(item)
        return normalized

    for file_path in json_files:
        if (file_path.name in ("phonetics.json", "cards_template.json", "cards_schema.json", "template.json", "schema.json")
                or file_path.name.endswith("_template.json") or file_path.name.endswith("_schema.json")):
            collected["skipped_files"].append(file_path.name)
            print(f"  [*] Skipped template/schema file: {file_path.name}")
            continue
        data = load_json_file(file_path)
        if data is None:
            continue

        dtype = detect_json_type(data)
        if dtype == "cards_dict":
            raw_cards = data.get("cards", [])
            if isinstance(raw_cards, list):
                normalized_cards = normalize_cards(raw_cards)
                collected["cards"].extend(normalized_cards)
                print(f"  [+] Loaded and normalized {len(normalized_cards)} cards from {file_path.name}")
            continue
        if dtype == "cards":
            normalized_cards = normalize_cards(data)
            collected["cards"].extend(normalized_cards)
            print(f"  [+] Loaded and normalized {len(normalized_cards)} cards from {file_path.name}")
        elif dtype == "quiz_structured":
            for lvl in ("easy", "medium", "hard"):
                if isinstance(data.get(lvl), list):
                    collected["quiz"][lvl].extend(data[lvl])
            print(f"  [+] Loaded structured quiz from {file_path.name}")
        elif dtype == "quiz_list":
            for q in data:
                if isinstance(q, dict):
                    lvl = q.get("level", "easy").lower()
                    collected["quiz"][lvl if lvl in collected["quiz"] else "easy"].append(q)
            print(f"  [+] Loaded {len(data)} quiz questions from {file_path.name}")
        elif dtype == "leitner":
            if collected["leitner"] is not None:
                print(f"[WARN] Multiple Leitner files detected. Merging challenges and settings from {file_path.name} into existing Leitner config.")
                existing_ch = collected["leitner"].setdefault("challenges", [])
                new_ch = data.get("challenges", [])
                seen_ch_ids = {c.get("id") or (c.get("card_id"), c.get("prompt")) for c in existing_ch if isinstance(c, dict)}
                for ch in new_ch:
                    if not isinstance(ch, dict):
                        continue
                    ch_key = ch.get("id") or (ch.get("card_id"), ch.get("prompt"))
                    if ch_key not in seen_ch_ids:
                        existing_ch.append(ch)
                        seen_ch_ids.add(ch_key)
                for k, v in data.items():
                    if k != "challenges":
                        collected["leitner"][k] = v
            else:
                collected["leitner"] = data
            print(f"  [+] Loaded Leitner config from {file_path.name}")
        elif isinstance(data, dict):
            collected["custom_config"].update(data)
            collected["file_configs"].update(data)
            print(f"  [*] Loaded config from {file_path.name}")

    phonetics_path = data_dir / "phonetics.json"
    if phonetics_path.exists():
        phonetics_data = load_json_file(phonetics_path)
        if phonetics_data is not None:
            collected["phonetics_loaded"] = True
            if isinstance(phonetics_data, dict) and isinstance(phonetics_data.get("phonetics"), dict):
                phonetics_data = phonetics_data["phonetics"]

            phonetics_lookup = {}
            if isinstance(phonetics_data, dict):
                entries = phonetics_data.items()
                for base, ph in entries:
                    key = str(base).strip().lower()
                    if key and isinstance(ph, dict):
                        phonetics_lookup[key] = ph
            elif isinstance(phonetics_data, list):
                for ph in phonetics_data:
                    if isinstance(ph, dict) and ph.get("base") is not None:
                        key = str(ph.get("base")).strip().lower()
                        if key:
                            phonetics_lookup[key] = ph

            for card in collected["cards"]:
                base_key = (card.get("base") or "").strip().lower()
                if base_key not in phonetics_lookup:
                    continue
                ph = phonetics_lookup[base_key]
                updated = False
                if "ipa" in ph and ph["ipa"]:
                    card["ipa"] = ph["ipa"]
                    updated = True
                if "tts_override" in ph and ph["tts_override"] is not None:
                    card["tts_override"] = ph["tts_override"]
                    updated = True
                if "note" in ph and ph["note"]:
                    existing_note = card.get("note")
                    if existing_note and existing_note.strip():
                        if ph["note"] not in existing_note:
                            card["note"] = f"{existing_note} — {ph['note']}"
                    else:
                        card["note"] = ph["note"]
                    updated = True
                if updated:
                    collected["phonetics_merged"] += 1

    return collected


def get_logo_base64(logo_dir: Path = LOGO_DIR) -> str:
    """Reads first supported image in logo_dir and returns data URL."""
    if not logo_dir.exists():
        return ""

    supported = {
        ".webp": "image/webp",
        ".png": "image/png",
        ".jpg": "image/jpeg",
        ".jpeg": "image/jpeg",
        ".svg": "image/svg+xml",
        ".gif": "image/gif",
        ".ico": "image/x-icon",
    }

    for f in sorted(logo_dir.iterdir()):
        ext = f.suffix.lower()
        if ext in supported and f.is_file():
            b64 = base64.b64encode(f.read_bytes()).decode("ascii")
            mime = supported[ext]
            return f"data:{mime};base64,{b64}"

    return ""


def build():
    if not TEMPLATE_PATH.exists():
        print(f"[!] Critical Error: Template file '{TEMPLATE_PATH.name}' not found!")
        sys.exit(1)

    app_config = {}
    if CONFIG_PATH.exists():
        app_config = load_json_file(CONFIG_PATH) or {}

    collected = collect_data()
    if collected["phonetics_loaded"]:
        print(f"    - Phonetics merged into {collected['phonetics_merged']} cards")

    if collected["file_configs"]:
        merged_config = dict(collected["file_configs"])
        merged_config.update(app_config)
        app_config = merged_config

    with open(TEMPLATE_PATH, "r", encoding="utf-8") as f:
        html = f.read()

    logo_data_url = get_logo_base64()

    # پشتیبانی از هر دو حالت: کلیدها در ریشه یا داخل شیء "app"
    cfg = app_config.get("app", {}) if isinstance(app_config.get("app"), dict) else app_config

    replacements = {
        "__APP_TITLE__": (
            cfg.get("title") or app_config.get("title") or (collected.get("deck_meta", {}).get("title") if isinstance(collected.get("deck_meta"), dict) else None) or "Irregular Verbs Flashcards"
        ),
        "__APP_SUBTITLE__": (
            cfg.get("subtitle") or app_config.get("subtitle") or "Learn & Master English Irregular Verbs"
        ),
        "__APP_BRAND__": (
            cfg.get("brand_name")
            or cfg.get("brand")
            or cfg.get("app_brand")
            or cfg.get("name")
            or app_config.get("brand_name")
            or app_config.get("brand")
            or "ChilaBoard"
        ),
        "__APP_BRAND_URL__": (
            cfg.get("brand_url")
            or cfg.get("brand_link")
            or cfg.get("url")
            or cfg.get("link")
            or app_config.get("brand_url")
            or "#"
        ),
        "__APP_LOGO_DATA_URL__": logo_data_url,
    }


    for token, val in replacements.items():
        html = html.replace(token, str(val))

    cards_json = json.dumps(collected["cards"], ensure_ascii=False, indent=2)
    has_quiz = any(len(v) > 0 for v in collected["quiz"].values())
    quiz_json = json.dumps(collected["quiz"], ensure_ascii=False, indent=2) if has_quiz else "null"
    config_json = json.dumps(app_config, ensure_ascii=False, indent=2)
    leitner_json = json.dumps(collected["leitner"], ensure_ascii=False, indent=2) if collected.get("leitner") else "null"

    placeholder_warnings = []
    injection_patterns = [
        ("CARDS", r"/\*__CARDS_DATA_PLACEHOLDER__\*/\s*(\[.*?\]|\{.*?\})", cards_json),
        ("QUIZ", r"/\*__QUIZ_DATA_PLACEHOLDER__\*/\s*(null|\[.*?\]|\{.*?\})", quiz_json),
        ("CONFIG", r"/\*__CONFIG_DATA_PLACEHOLDER__\*/\s*\{.*?\}", config_json),
        ("LEITNER", r"/\*__LEITNER_DATA_PLACEHOLDER__\*/\s*(null|\[.*?\]|\{.*?\})", leitner_json),
    ]
    for label, pattern, replacement in injection_patterns:
        marker = f"/*__{label}_DATA_PLACEHOLDER__*/"
        start = html.find(marker)
        if start < 0:
            warning = f"[WARN] Placeholder '__{label}_DATA_PLACEHOLDER__' not found in template!"
            print(warning)
            placeholder_warnings.append(label)
            continue
        end = start + len(marker)
        # Consume following whitespace/comments and an existing JSON value, if present.
        pos = end
        while True:
            while pos < len(html) and html[pos].isspace():
                pos += 1
            if html.startswith('/*', pos):
                close = html.find('*/', pos + 2)
                if close >= 0:
                    pos = close + 2
                    continue
            if html.startswith('//', pos):
                nl = html.find('\n', pos + 2)
                pos = len(html) if nl < 0 else nl + 1
                continue
            break
        if pos < len(html) and html[pos] in '{["-0123456789tfn':
            try:
                _, consumed = json.JSONDecoder().raw_decode(html[pos:])
                end = pos + consumed
            except json.JSONDecodeError:
                pass
        html = html[:start] + replacement + html[end:]

    DIST_DIR.mkdir(parents=True, exist_ok=True)
    with open(DIST_OUTPUT_PATH, "w", encoding="utf-8") as f:
        f.write(html)

    with open(ROOT_OUTPUT_PATH, "w", encoding="utf-8") as f:
        f.write(html)

    easy_cnt = len(collected["quiz"]["easy"])
    med_cnt = len(collected["quiz"]["medium"])
    hard_cnt = len(collected["quiz"]["hard"])
    total_quiz = easy_cnt + med_cnt + hard_cnt

    leitner = collected.get("leitner")
    challenges = leitner.get("challenges", []) if isinstance(leitner, dict) else []
    card_ids_set = {str(c.get("id")) for c in collected["cards"] if isinstance(c, dict) and "id" in c}
    valid_matches = sum(1 for ch in challenges if str(ch.get("card_id", "")) in card_ids_set)
    missing_ids = [str(ch.get("card_id", "")) for ch in challenges if str(ch.get("card_id", "")) not in card_ids_set]
    print("\n[+] Build completed successfully:")
    print(f"    - Dist output: {DIST_OUTPUT_PATH.relative_to(BASE_DIR)}")
    print(f"    - Root output: {ROOT_OUTPUT_PATH.relative_to(BASE_DIR)}")
    print("\nExecution Summary:")
    print(f"    - Total Cards: {len(collected['cards'])}")
    print(f"    - Quiz: {total_quiz} questions (Easy: {easy_cnt}, Medium: {med_cnt}, Hard: {hard_cnt})" if has_quiz else "    - Quiz: None (injected null)")
    print(f"    - Leitner: {'Present' if leitner else 'Absent'}; Challenges: {len(challenges)}; Card ID matches: {valid_matches}/{len(challenges)}" + (f"; missing IDs: {', '.join(missing_ids)}" if missing_ids else ""))
    for label, _, _ in injection_patterns:
        print(f"    - Placeholder {label}: {'WARN (not found)' if label in placeholder_warnings else 'OK'}")
    print(f"    - Skipped files: {', '.join(collected['skipped_files']) if collected['skipped_files'] else 'None'}")
    print(f"    - Placeholder warnings: {len(placeholder_warnings)}")


if __name__ == "__main__":
    build()
